#!/usr/bin/env bash
set -euo pipefail
umask 077

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$root"
runtime="$root/var/arbio-local"
web_url=http://127.0.0.1:5173
api_url=http://127.0.0.1:8000

fail() {
	printf '%s\n' "$*" >&2
	exit 1
}

operation=start
case "${1:-}" in
	stop|restart) operation="$1"; shift ;;
esac
mode=
if (( $# > 1 )); then fail 'Usage: start.sh [--fixtures|--live]'; fi
case "${1:-}" in
	--fixtures) mode=fixtures ;;
	--live) mode=live ;;
	'') ;;
	*) fail 'Choose --fixtures or --live.' ;;
esac
if [[ "$operation" == stop && -n "$mode" ]]; then fail 'Usage: stop.sh'; fi

mkdir -p "$runtime"
exec 9>"$runtime/lifecycle.lock"
flock 9

process_identity() {
	local pid="$1" stat
	local -a fields
	IFS= read -r stat 2>/dev/null <"/proc/$pid/stat" || return 1
	read -r -a fields <<< "${stat##*) }"
	[[ "${fields[2]:-}" == "$pid" && "${fields[3]:-}" == "$pid" && "${fields[0]}" != Z ]] || return 1
	printf '%s\n' "${fields[19]}"
}

running() {
	local name="$1" expected
	[[ -f "$runtime/$name.pid" ]] || return 1
	read -r service_pid expected < "$runtime/$name.pid" || return 1
	[[ "$service_pid" =~ ^[1-9][0-9]*$ && "$(process_identity "$service_pid")" == "$expected" && -n "$expected" ]]
}

stop_service() {
	local name="$1" pid attempt
	if running "$name"; then
		pid="$service_pid"
		kill -TERM -- "-$pid" 2>/dev/null || true
		for (( attempt=0; attempt<40; attempt++ )); do
			running "$name" || break
			sleep .1
		done
		if running "$name"; then
			printf '%s did not stop. See %s/%s.log\n' "$name" "$runtime" "$name" >&2
			return 1
		fi
		printf 'Stopped %s.\n' "$name"
	fi
	rm -f -- "$runtime/$name.pid"
}

if [[ "$operation" == stop ]]; then
	stop_service worker
	stop_service web
	stop_service api
	exit 0
fi

if [[ -z "$mode" && "$operation" == restart && -f "$runtime/mode" ]]; then
	read -r mode < "$runtime/mode"
fi
if [[ -z "$mode" ]]; then
	if [[ -f server/app/main.py ]]; then mode=live; else mode=fixtures; fi
fi
case "$mode" in
	live) [[ -f server/app/main.py && -f server/uv.lock ]] || fail 'Live mode needs server/app/main.py and server/uv.lock.' ;;
	fixtures) ;;
	*) fail 'Invalid saved mode. Choose --fixtures or --live.' ;;
esac

if [[ "$operation" == restart ]]; then
	stop_service worker
	stop_service web
	stop_service api
elif running web || running api; then
	previous_mode="$(cat "$runtime/mode" 2>/dev/null || true)"
	if [[ "$previous_mode" == "$mode" ]] && running web && { [[ "$mode" == fixtures ]] || running api; }; then
		printf 'Already running in %s mode at %s.\n' "$mode" "$web_url"
		exit 0
	fi
	fail 'An Arbio service is already running. Use restart.sh to replace it.'
fi

require_free_port() {
	local port="$1"
	node -e 'const s = require("node:net").createServer(); s.on("error", () => { process.exitCode = 1 }); s.listen(Number(process.argv[1]), "127.0.0.1", () => s.close())' "$port" ||
		fail "Port $port is already in use."
}

require_free_port 5173
if [[ "$mode" == live ]]; then require_free_port 8000; fi

[[ -f web/node_modules/vite/bin/vite.js ]] || npm --prefix web ci
if [[ "$mode" == live ]]; then
	(cd server && uv sync --locked)
fi

start_service() {
	local name="$1" directory="$2" url="$3" pid identity attempt
	shift 3
	(
		exec 9>&-
		cd "$directory"
		exec setsid "$@"
	) </dev/null >"$runtime/$name.log" 2>&1 &
	pid=$!

	for (( attempt=0; attempt<100; attempt++ )); do
		if identity="$(process_identity "$pid")"; then
			printf '%s %s\n' "$pid" "$identity" >"$runtime/$name.pid"
			if curl --fail --silent --max-time 1 "$url" >/dev/null && running "$name"; then
				return 0
			fi
		elif ! kill -0 "$pid" 2>/dev/null; then
			break
		fi
		sleep .1
	done
	printf '%s failed to start. See %s/%s.log\n' "$name" "$runtime" "$name" >&2
	return 1
}

cleanup_start() {
	local result=$?
	if (( result != 0 )); then
		stop_service worker || true
		stop_service web || true
		stop_service api || true
	fi
}
trap cleanup_start EXIT

start_worker() {
	local dir="$root/integrations/phone-agent" pid identity attempt
	[[ -f "$dir/pyproject.toml" ]] || return 0
	[[ -x "$dir/.venv/bin/python" ]] || (cd "$dir" && uv sync --python 3.12 --locked)
	[[ -x "$dir/.venv/bin/python" ]] || return 0
	(
		exec 9>&-
		cd "$dir"
		exec setsid .venv/bin/python -m phone_agent.worker start --drain-timeout 0
	) </dev/null >"$runtime/worker.log" 2>&1 &
	pid=$!
	for (( attempt=0; attempt<60; attempt++ )); do
		if identity="$(process_identity "$pid")"; then
			printf '%s %s\n' "$pid" "$identity" >"$runtime/worker.pid"
			if grep -q 'registered worker' "$runtime/worker.log" 2>/dev/null && running worker; then
				printf 'Started LiveKit phone-agent worker.\n'
				return 0
			fi
		elif ! kill -0 "$pid" 2>/dev/null; then
			break
		fi
		sleep .2
	done
	printf 'LiveKit worker did not register yet; see %s/worker.log\n' "$runtime" >&2
	return 0
}

vite_args=(--host 127.0.0.1 --port 5173 --strictPort)
if [[ "$mode" == live ]]; then
	start_service api "$root/server" "$api_url/openapi.json" env APP_ORIGIN="${APP_ORIGIN:-$web_url}" \
		.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
	start_worker
else
	vite_args+=(--mode fixtures)
fi
start_service web "$root/web" "$web_url/" node node_modules/vite/bin/vite.js "${vite_args[@]}"
printf '%s\n' "$mode" >"$runtime/mode"
printf 'Running in %s mode. Guest: %s/   Staff: %s/ops\nLogs: %s\n' "$mode" "$web_url" "$web_url" "$runtime"
