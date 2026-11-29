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
no_browser=0
if [[ "${ARBIO_NO_BROWSER:-0}" == 1 ]]; then no_browser=1; fi

for arg in "$@"; do
	case "$arg" in
		--fixtures)
			[[ -z "$mode" ]] || fail 'Choose either --fixtures or --live.'
			mode=fixtures
			;;
		--live)
			[[ -z "$mode" ]] || fail 'Choose either --fixtures or --live.'
			mode=live
			;;
		--no-browser)
			no_browser=1
			;;
		*)
			fail 'Usage: start.sh [--fixtures|--live] [--no-browser]'
			;;
	esac
done
if [[ "$operation" == stop && ( -n "$mode" || $# -gt 0 ) ]]; then
	fail 'Usage: stop.sh'
fi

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

get_cloudflared_url() {
	[[ -f "$runtime/cloudflared.log" ]] || return 0
	grep -oE 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' "$runtime/cloudflared.log" 2>/dev/null | head -n 1 || true
}

ensure_cloudflared() {
	local cf_bin url pid identity attempt
	if running cloudflared; then
		url="$(get_cloudflared_url)"
		if [[ -n "$url" ]]; then
			printf '%s\n' "$url"
			return 0
		fi
	fi
	cf_bin="$(command -v cloudflared 2>/dev/null || true)"
	if [[ -z "$cf_bin" && -x "${HOME}/.local/bin/cloudflared" ]]; then
		cf_bin="${HOME}/.local/bin/cloudflared"
	fi
	[[ -n "$cf_bin" ]] || return 0
	rm -f -- "$runtime/cloudflared.log"
	(
		exec 9>&-
		cd "$root"
		exec setsid "$cf_bin" tunnel --url "$api_url"
	) </dev/null >"$runtime/cloudflared.log" 2>&1 &
	pid=$!
	for (( attempt=0; attempt<60; attempt++ )); do
		if identity="$(process_identity "$pid")"; then
			printf '%s %s\n' "$pid" "$identity" >"$runtime/cloudflared.pid"
		elif ! kill -0 "$pid" 2>/dev/null; then
			break
		fi
		url="$(get_cloudflared_url)"
		if [[ -n "$url" ]]; then
			printf 'Started Cloudflare tunnel: %s\n' "$url" >&2
			printf '%s\n' "$url"
			return 0
		fi
		sleep .25
	done
	stop_service cloudflared >/dev/null 2>&1 || true
	printf 'cloudflared did not expose an HTTPS tunnel. See %s/cloudflared.log\n' "$runtime" >&2
	return 0
}

ensure_tunnel() {
	local url
	url="$(ensure_cloudflared)"
	if [[ -n "$url" ]]; then
		printf '%s\n' "$url"
		return 0
	fi
	ensure_ngrok
}

get_ngrok_url() {
	local payload
	payload="$(curl --fail --silent --max-time 2 http://127.0.0.1:4040/api/tunnels 2>/dev/null || true)"
	[[ -n "$payload" ]] || return 0
	python3 -c '
import json, sys
try:
    tunnels = json.loads(sys.stdin.read()).get("tunnels") or []
    for t in tunnels:
        u = str(t.get("public_url") or "")
        if u.startswith("https://"):
            print(u.rstrip("/"))
            break
except Exception:
    pass
' <<<"$payload"
}

ensure_ngrok() {
	local url pid identity attempt
	url="$(get_ngrok_url)"
	if [[ -n "$url" ]]; then
		printf '%s\n' "$url"
		return 0
	fi
	command -v ngrok >/dev/null 2>&1 || return 0
	(
		exec 9>&-
		cd "$root"
		exec setsid ngrok http 127.0.0.1:8000
	) </dev/null >"$runtime/ngrok.log" 2>&1 &
	pid=$!
	for (( attempt=0; attempt<40; attempt++ )); do
		if identity="$(process_identity "$pid")"; then
			printf '%s %s\n' "$pid" "$identity" >"$runtime/ngrok.pid"
		elif ! kill -0 "$pid" 2>/dev/null; then
			break
		fi
		url="$(get_ngrok_url)"
		if [[ -n "$url" ]]; then
			printf 'Started ngrok tunnel: %s\n' "$url" >&2
			printf '%s\n' "$url"
			return 0
		fi
		sleep .2
	done
	stop_service ngrok >/dev/null 2>&1 || true
	printf 'ngrok did not expose an HTTPS tunnel. See %s/ngrok.log\n' "$runtime" >&2
	return 0
}

sync_vonage_webhooks() {
	local public_base="$1" res
	[[ -n "$public_base" ]] || return 0
	res="$(cd "$root/server" && .venv/bin/python -m app.local_boot sync-vonage "$public_base" 2>/dev/null | tail -n 1 || true)"
	case "$res" in
		SYNCED)
			printf 'Synced Vonage Voice webhooks to %s.\n' "$public_base"
			;;
		UNCHANGED)
			printf 'Vonage Voice webhooks already synced to %s.\n' "$public_base"
			;;
		MISSING_KEY)
			printf 'Updated PUBLIC_WEBHOOK_BASE_URL in .env; skipped Vonage webhook sync (place private key at .secrets/vonage-private.key).\n' >&2
			;;
		SKIPPED|'')
			;;
		*)
			printf 'Vonage webhook sync warning (%s).\n' "$res" >&2
			;;
	esac
}

open_session_browsers() {
	local run_mode="$1"
	(( no_browser == 0 )) || return 0
	[[ -n "${DISPLAY:-}" || -n "${WAYLAND_DISPLAY:-}" ]] || return 0

	local -a found_bins=() found_names=() found_private=()
	local bin name priv
	for spec in \
		'google-chrome-stable:Chrome:--incognito' \
		'google-chrome:Chrome:--incognito' \
		'chromium:Chromium:--incognito' \
		'chromium-browser:Chromium:--incognito' \
		'brave:Brave:--incognito' \
		'brave-browser:Brave:--incognito' \
		'microsoft-edge:Edge:--inprivate' \
		'firefox:Firefox:--private-window'; do
		IFS=: read -r bin name priv <<<"$spec"
		if command -v "$bin" >/dev/null 2>&1; then
			local seen=0 existing
			for existing in "${found_names[@]}"; do
				if [[ "$existing" == "$name" ]]; then seen=1; break; fi
			done
			if (( seen == 0 )); then
				found_bins+=("$(command -v "$bin")")
				found_names+=("$name")
				found_private+=("$priv")
			fi
		fi
	done
	(( ${#found_bins[@]} > 0 )) || return 0

	local staff_bin="${found_bins[0]}" staff_name="${found_names[0]}"
	local guest_idx=0
	if (( ${#found_bins[@]} >= 2 )); then guest_idx=1; fi
	local guest_bin="${found_bins[$guest_idx]}"
	local guest_name="${found_names[$guest_idx]}"
	local guest_priv="${found_private[$guest_idx]}"

	local staff_url="$web_url/map" guest_url="$web_url/help" raw_json parsed_staff parsed_guest
	local auto_session=0
	if grep -qE '^ARBIO_AUTO_SESSION=(1|true|yes)$' "$root/.env" 2>/dev/null; then
		auto_session=1
	fi
	if [[ "$run_mode" == live && "$auto_session" == 0 ]]; then
		raw_json="$(cd "$root/server" && APP_ORIGIN="${APP_ORIGIN:-$web_url}" .venv/bin/python -m app.local_boot issue-links 2>/dev/null || true)"
		if [[ -n "$raw_json" ]]; then
			{
				IFS= read -r parsed_staff || true
				IFS= read -r parsed_guest || true
			} < <(python3 -c '
import json, sys
try:
    d = json.loads(sys.stdin.read())
    print(d.get("staff") or "")
    print(d.get("guest") or "")
except Exception:
    pass
' <<<"$raw_json")
			[[ -n "$parsed_staff" ]] && staff_url="$parsed_staff"
			[[ -n "$parsed_guest" ]] && guest_url="$parsed_guest"
		fi
	fi

	(exec 9>&-; exec setsid "$staff_bin" --new-window "$staff_url") </dev/null >/dev/null 2>&1 &
	sleep .3
	(exec 9>&-; exec setsid "$guest_bin" "$guest_priv" --new-window "$guest_url") </dev/null >/dev/null 2>&1 &
	printf 'Opened Staff (/map) in %s and Guest (/help) in %s private window.\n' "$staff_name" "$guest_name"
}

if [[ "$operation" == stop ]]; then
	stop_service staff-worker
	stop_service worker
	stop_service web
	stop_service api
	stop_service cloudflared
	stop_service ngrok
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
	stop_service staff-worker
	stop_service worker
	stop_service web
	stop_service api
elif running web || running api; then
	previous_mode="$(cat "$runtime/mode" 2>/dev/null || true)"
	if [[ "$previous_mode" == "$mode" ]] && running web && { [[ "$mode" == fixtures ]] || running api; }; then
		printf 'Already running in %s mode at %s.\n' "$mode" "$web_url"
		open_session_browsers "$mode"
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

if [[ ! -f web/node_modules/vite/bin/vite.js ]]; then
	if ! command -v npm >/dev/null 2>&1; then
		fnm_bin="$(ls -d "${HOME}/.local/share/fnm/node-versions/"*/installation/bin 2>/dev/null | tail -n 1 || true)"
		[[ -n "$fnm_bin" ]] && export PATH="$fnm_bin:$PATH"
	fi
	npm --prefix web ci
fi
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
		stop_service staff-worker || true
		stop_service worker || true
		stop_service web || true
		stop_service api || true
	fi
}
trap cleanup_start EXIT

start_worker() {
	local name="$1" staff_voice="$2" dir="$root/integrations/phone-agent" pid identity attempt
	[[ -f "$dir/pyproject.toml" ]] || return 0
	[[ -x "$dir/.venv/bin/python" ]] || (cd "$dir" && uv sync --python 3.12 --locked)
	[[ -x "$dir/.venv/bin/python" ]] || return 0
	(
		exec 9>&-
		cd "$dir"
		exec setsid env ARBIO_STAFF_VOICE_WORKER="$staff_voice" LIVEKIT_STAFF_AGENT_NAME="$staff_agent_name" .venv/bin/python -m phone_agent.worker start --drain-timeout 0
	) </dev/null >"$runtime/$name.log" 2>&1 &
	pid=$!
	for (( attempt=0; attempt<120; attempt++ )); do
		if identity="$(process_identity "$pid")"; then
			printf '%s %s\n' "$pid" "$identity" >"$runtime/$name.pid"
			if grep -q 'registered worker' "$runtime/$name.log" 2>/dev/null && running "$name"; then
				printf 'Started LiveKit %s.\n' "$name"
				return 0
			fi
		elif ! kill -0 "$pid" 2>/dev/null; then
			break
		fi
		sleep .2
	done
	printf 'LiveKit %s did not register yet; see %s/%s.log\n' "$name" "$runtime" "$name" >&2
	return 0
}

vite_args=(--host 127.0.0.1 --port 5173 --strictPort)
if [[ "$mode" == live ]]; then
	tunnel_url="$(ensure_tunnel)"
	staff_agent_name="${LIVEKIT_STAFF_AGENT_NAME:-arbio-staff-local-$(hostname)-$(id -u)-$$}"
	api_env=(APP_ORIGIN="${APP_ORIGIN:-$web_url}" LIVEKIT_STAFF_AGENT_NAME="$staff_agent_name")
	if [[ -n "$tunnel_url" ]]; then
		api_env+=(PUBLIC_WEBHOOK_BASE_URL="$tunnel_url")
		sync_vonage_webhooks "$tunnel_url"
	fi
	if [[ ! -f "$root/var/cases.sqlite3" ]]; then
		(cd "$root/server" && .venv/bin/python -m app.import_pack >/dev/null)
	fi
	start_service api "$root/server" "$api_url/openapi.json" env "${api_env[@]}" \
		.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
	start_worker worker 0
	start_worker staff-worker 1
else
	vite_args+=(--mode fixtures)
fi
start_service web "$root/web" "$web_url/" node node_modules/vite/bin/vite.js "${vite_args[@]}"
printf '%s\n' "$mode" >"$runtime/mode"
printf 'Running in %s mode. Guest: %s/   Staff: %s/ops\nLogs: %s\n' "$mode" "$web_url" "$web_url" "$runtime"
open_session_browsers "$mode"
