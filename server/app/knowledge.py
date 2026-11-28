import json
import re
from datetime import UTC, datetime

import clickhouse_connect
import httpx

from .store import settings


def embedding(text):
    model = settings.gemini_embedding_model.removeprefix("models/")
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+", model):
        raise ValueError("Configure GEMINI_EMBEDDING_MODEL.")
    response = httpx.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:embedContent",
        headers={"x-goog-api-key": settings.google_api_key},
        json={"model": f"models/{model}", "content": {"parts": [{"text": text}]}},
        timeout=8,
    )
    response.raise_for_status()
    return response.json()["embedding"]["values"]


def connect():
    return clickhouse_connect.get_client(host=settings.clickhouse_host, port=settings.clickhouse_port,
                                         username=settings.clickhouse_user, password=settings.clickhouse_password,
                                         database=settings.clickhouse_database, secure=True, connect_timeout=5)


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
        source = [(org, revision, kind, key, unit or "", datetime.fromisoformat(at).astimezone(UTC), body)
                  for _, kind, key, unit, at, body in records]
        client.insert("arbio_source_records", source, column_names=[
            "org", "revision", "kind", "source_id", "unit", "effective_at", "body",
        ])
        if not settings.google_api_key or not settings.gemini_embedding_model:
            return 0
        chunks = []
        for _, _, kind, key, _, at, body in (row for row in source if row[2] == "knowledge"):
            note = json.loads(body)
            excerpt = "\n".join(note[key] for key in ("title", "summary", "body") if note.get(key))
            scopes = [link["resourceId"] for link in note["links"] if link["linkMode"] == "include"]
            if scopes:
                vector = embedding(excerpt)
                chunks.extend((org, revision, key, scope, at, settings.gemini_embedding_model, len(vector), excerpt, vector)
                              for scope in scopes)
        if chunks:
            client.insert("arbio_knowledge_chunks", chunks, column_names=[
                "org", "revision", "source_id", "scope_id", "effective_at", "model", "dimensions", "excerpt", "embedding",
            ])
        return len(chunks)


def search(org, revision, scope_ids, query):
    vector = embedding(query)
    with connect() as client:
        return client.query(
            """SELECT source_id, scope_id, effective_at, excerpt
               FROM arbio_knowledge_chunks FINAL
               WHERE org={org:String} AND revision={revision:String} AND scope_id IN {scopes:Array(String)}
                 AND effective_at <= now() AND model={model:String} AND dimensions={dimensions:UInt16}
               ORDER BY cosineDistance(embedding, {vector:Array(Float32)}) LIMIT 5""",
            parameters=dict(org=org, revision=revision, scopes=scope_ids, model=settings.gemini_embedding_model,
                            dimensions=len(vector), vector=vector),
        ).result_rows
