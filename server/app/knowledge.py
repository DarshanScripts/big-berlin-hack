import json
import math
import re
import threading
import time
from collections import OrderedDict
from datetime import UTC, datetime
from threading import Lock

import clickhouse_connect
import httpx

from .store import settings, transaction

_http_lock = Lock()
_http_client: httpx.Client | None = None
_embed_lock = Lock()
_embed_cache: OrderedDict[tuple[str, str], tuple[list[float], float]] = OrderedDict()
_EMBED_CACHE_MAX = 512

_ch_lock = Lock()
_ch_client = None
_vector_lock = Lock()
_vector_chunks: list[dict] = []
_vector_loaded_at = 0.0
_vector_refreshing = False
_VECTOR_TTL_SECONDS = 300.0


def _get_http() -> httpx.Client:
    global _http_client
    with _http_lock:
        if _http_client is None or _http_client.is_closed:
            _http_client = httpx.Client(
                timeout=6.0,
                limits=httpx.Limits(max_keepalive_connections=8, max_connections=16),
            )
        return _http_client


def _unit_vector(values: list[float]) -> tuple[list[float], float]:
    norm = math.sqrt(sum(v * v for v in values))
    if norm <= 0.0:
        return values, 0.0
    return [v / norm for v in values], norm


def _ensure_utc(value) -> datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def embedding(text: str) -> list[float]:
    model = settings.gemini_embedding_model.removeprefix("models/")
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+", model):
        raise ValueError("Configure GEMINI_EMBEDDING_MODEL.")
    key = (model, re.sub(r"\s+", " ", text.strip().lower()))
    with _embed_lock:
        cached = _embed_cache.get(key)
        if cached is not None:
            _embed_cache.move_to_end(key)
            return cached[0]
    response = _get_http().post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:embedContent",
        headers={"x-goog-api-key": settings.google_api_key},
        json={"model": f"models/{model}", "content": {"parts": [{"text": text}]}},
    )
    response.raise_for_status()
    values = [float(x) for x in response.json()["embedding"]["values"]]
    with _embed_lock:
        _embed_cache[key] = (values, time.monotonic())
        _embed_cache.move_to_end(key)
        while len(_embed_cache) > _EMBED_CACHE_MAX:
            _embed_cache.popitem(last=False)
    return values


def connect():
    return clickhouse_connect.get_client(
        host=settings.clickhouse_host,
        port=settings.clickhouse_port,
        username=settings.clickhouse_user,
        password=settings.clickhouse_password,
        database=settings.clickhouse_database,
        secure=True,
        connect_timeout=5,
        send_receive_timeout=10,
    )


def _pooled_client():
    global _ch_client
    with _ch_lock:
        if _ch_client is None:
            _ch_client = connect()
        return _ch_client


def _reset_pooled_client():
    global _ch_client
    with _ch_lock:
        if _ch_client is not None:
            try:
                _ch_client.close()
            except Exception:
                pass
            _ch_client = None


def invalidate_cache():
    global _vector_loaded_at
    with _vector_lock:
        _vector_chunks.clear()
        _vector_loaded_at = 0.0


def _load_sqlite_vectors() -> list[dict]:
    try:
        with transaction() as db:
            rows = db.execute(
                """SELECT org, revision, source_id, scope_id, effective_at, model, dimensions, excerpt, embedding
                   FROM knowledge_vectors"""
            ).fetchall()
    except Exception:
        return []
    loaded = []
    for row in rows:
        try:
            vec = [float(x) for x in json.loads(row["embedding"])]
        except Exception:
            continue
        unit_vec, norm = _unit_vector(vec)
        if norm <= 0.0:
            continue
        at = _ensure_utc(row["effective_at"])
        loaded.append({
            "org": str(row["org"]),
            "revision": str(row["revision"]),
            "source_id": str(row["source_id"]),
            "scope_id": str(row["scope_id"]),
            "effective_at": at,
            "model": str(row["model"]),
            "dimensions": int(row["dimensions"]),
            "excerpt": str(row["excerpt"]),
            "unit_vec": unit_vec,
        })
    return loaded


def _save_sqlite_vectors(loaded: list[dict]) -> None:
    if not loaded:
        return
    try:
        with transaction(write=True) as db:
            for item in loaded:
                at = item["effective_at"]
                at_str = at.isoformat() if isinstance(at, datetime) else str(at)
                db.execute(
                    """INSERT OR REPLACE INTO knowledge_vectors
                       (org, revision, source_id, scope_id, effective_at, model, dimensions, excerpt, embedding)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        item["org"],
                        item["revision"],
                        item["source_id"],
                        item["scope_id"],
                        at_str,
                        item["model"],
                        item["dimensions"],
                        item["excerpt"],
                        json.dumps(item["unit_vec"]),
                    ),
                )
    except Exception:
        pass


def _refresh_from_clickhouse() -> int:
    global _vector_loaded_at, _vector_refreshing
    if not settings.clickhouse_host:
        return 0
    try:
        for attempt in range(2):
            try:
                client = _pooled_client()
                rows = client.query(
                    """SELECT org, revision, source_id, scope_id, effective_at, model, dimensions, excerpt, embedding
                       FROM arbio_knowledge_chunks FINAL
                       WHERE effective_at <= now()"""
                ).result_rows
                loaded = []
                for org, revision, source_id, scope_id, effective_at, model, dims, excerpt, emb in rows:
                    vec = [float(x) for x in emb]
                    unit_vec, norm = _unit_vector(vec)
                    if norm <= 0.0:
                        continue
                    at = _ensure_utc(effective_at)
                    loaded.append({
                        "org": str(org),
                        "revision": str(revision),
                        "source_id": str(source_id),
                        "scope_id": str(scope_id),
                        "effective_at": at,
                        "model": str(model),
                        "dimensions": int(dims),
                        "excerpt": str(excerpt),
                        "unit_vec": unit_vec,
                    })
                if loaded:
                    with _vector_lock:
                        _vector_chunks[:] = loaded
                        _vector_loaded_at = time.monotonic()
                    _save_sqlite_vectors(loaded)
                return len(loaded)
            except Exception:
                _reset_pooled_client()
                if attempt == 1:
                    return 0
        return 0
    finally:
        with _vector_lock:
            _vector_refreshing = False


def _trigger_background_refresh() -> None:
    global _vector_refreshing
    if not settings.clickhouse_host:
        return
    with _vector_lock:
        if _vector_refreshing:
            return
        _vector_refreshing = True
    threading.Thread(target=_refresh_from_clickhouse, daemon=True).start()


def warm_cache(force: bool = False) -> int:
    global _vector_loaded_at
    now_mono = time.monotonic()
    with _vector_lock:
        if not force and _vector_chunks and (now_mono - _vector_loaded_at) < _VECTOR_TTL_SECONDS:
            return len(_vector_chunks)
    if not force:
        local = _load_sqlite_vectors()
        if local:
            with _vector_lock:
                _vector_chunks[:] = local
                _vector_loaded_at = time.monotonic()
            _trigger_background_refresh()
            return len(local)
    return _refresh_from_clickhouse()


def publish(org, revision, records):
    with connect() as client:
        client.command("""CREATE TABLE IF NOT EXISTS arbio_source_records (
            org String, revision String, kind String, source_id String, unit String,
            effective_at DateTime64(3, 'UTC'), body String
        ) ENGINE = ReplacingMergeTree ORDER BY (org, revision, kind, source_id)""")
        client.command("""CREATE TABLE IF NOT EXISTS arbio_knowledge_chunks (
            org String, revision String, source_id String, scope_id String,
            effective_at DateTime64(3, 'UTC'), model String, dimensions UInt16,
            excerpt String, embedding Array(Float32)
        ) ENGINE = ReplacingMergeTree ORDER BY (org, revision, source_id, scope_id, model)""")
        source = [
            (org, revision, kind, key, unit or "", datetime.fromisoformat(at).astimezone(UTC), body)
            for _, kind, key, unit, at, body in records
        ]
        client.insert("arbio_source_records", source, column_names=[
            "org", "revision", "kind", "source_id", "unit", "effective_at", "body",
        ])
        if not settings.google_api_key or not settings.gemini_embedding_model:
            invalidate_cache()
            return 0
        chunks = []
        loaded = []
        for _, _, kind, key, _, at, body in (row for row in source if row[2] == "knowledge"):
            note = json.loads(body)
            excerpt = "\n".join(note[key] for key in ("title", "summary", "body") if note.get(key))
            scopes = [link["resourceId"] for link in note["links"] if link["linkMode"] == "include"]
            if scopes:
                vector = embedding(excerpt)
                unit_vec, norm = _unit_vector(vector)
                for scope in scopes:
                    chunks.append((
                        org, revision, key, scope, at, settings.gemini_embedding_model, len(vector), excerpt, vector
                    ))
                    if norm > 0.0:
                        loaded.append({
                            "org": str(org),
                            "revision": str(revision),
                            "source_id": str(key),
                            "scope_id": str(scope),
                            "effective_at": at,
                            "model": settings.gemini_embedding_model,
                            "dimensions": len(vector),
                            "excerpt": excerpt,
                            "unit_vec": unit_vec,
                        })
        if chunks:
            client.insert("arbio_knowledge_chunks", chunks, column_names=[
                "org", "revision", "source_id", "scope_id", "effective_at", "model", "dimensions", "excerpt", "embedding",
            ])
        if loaded:
            with _vector_lock:
                _vector_chunks[:] = loaded
                _vector_loaded_at = time.monotonic()
            _save_sqlite_vectors(loaded)
        else:
            invalidate_cache()
        return len(chunks)


def search(org, revision, scope_ids, query):
    vector = embedding(query)
    dims = len(vector)
    with _vector_lock:
        has_chunks = bool(_vector_chunks)
        stale = (time.monotonic() - _vector_loaded_at) >= _VECTOR_TTL_SECONDS
    if not has_chunks:
        warm_cache()
    elif stale:
        _trigger_background_refresh()

    scope_set = set(scope_ids) if scope_ids else None
    with _vector_lock:
        snapshot = list(_vector_chunks)
    if snapshot:
        q_unit, q_norm = _unit_vector(vector)
        if q_norm > 0.0:
            scored = []
            for row in snapshot:
                if (
                    row["org"] == org
                    and row["revision"] == revision
                    and (scope_set is None or row["scope_id"] in scope_set)
                    and row["model"] == settings.gemini_embedding_model
                    and row["dimensions"] == dims
                ):
                    dot = sum(a * b for a, b in zip(q_unit, row["unit_vec"]))
                    scored.append((1.0 - dot, row))
            if scored:
                scored.sort(key=lambda item: item[0])
                return [
                    (r["source_id"], r["scope_id"], r["effective_at"], r["excerpt"])
                    for _, r in scored[:5]
                ]

    client = _pooled_client()
    if scope_ids:
        raw_rows = client.query(
            """SELECT source_id, scope_id, effective_at, excerpt
               FROM arbio_knowledge_chunks FINAL
               WHERE org={org:String} AND revision={revision:String} AND scope_id IN {scopes:Array(String)}
                 AND effective_at <= now() AND model={model:String} AND dimensions={dimensions:UInt16}
               ORDER BY cosineDistance(embedding, {vector:Array(Float32)}) LIMIT 5""",
            parameters=dict(
                org=org,
                revision=revision,
                scopes=list(scope_ids),
                model=settings.gemini_embedding_model,
                dimensions=dims,
                vector=vector,
            ),
        ).result_rows
    else:
        raw_rows = client.query(
            """SELECT source_id, scope_id, effective_at, excerpt
               FROM arbio_knowledge_chunks FINAL
               WHERE org={org:String} AND revision={revision:String}
                 AND effective_at <= now() AND model={model:String} AND dimensions={dimensions:UInt16}
               ORDER BY cosineDistance(embedding, {vector:Array(Float32)}) LIMIT 5""",
            parameters=dict(
                org=org,
                revision=revision,
                model=settings.gemini_embedding_model,
                dimensions=dims,
                vector=vector,
            ),
        ).result_rows
    return [(sid, sc, _ensure_utc(at), exc) for sid, sc, at, exc in raw_rows]
