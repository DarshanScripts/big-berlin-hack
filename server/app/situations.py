import json
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends

from .contracts import Payload
from .store import Problem, transaction

Cluster = Literal["arrivals", "repairs", "stay", "bookings"]

CLUSTERS: dict[str, Cluster] = {
    "S01": "repairs", "S02": "arrivals", "S03": "stay", "S04": "repairs",
    "S05": "arrivals", "S06": "bookings", "S07": "bookings", "S08": "bookings",
    "S09": "repairs", "S10": "stay", "S11": "stay", "S12": "stay",
    "S13": "arrivals", "S14": "stay",
}


class SituationRow(Payload):
    id: str
    title: str
    cluster: Cluster
    units: list[str]
    snapshotAt: datetime


class HistoryEvent(Payload):
    id: str
    kind: Literal["message", "repair", "reservation"]
    timestamp: datetime
    title: str
    detail: str


class Situation(SituationRow):
    brief: str
    events: list[HistoryEvent]


def situation_router(staff):
    router = APIRouter(prefix="/api/ops/situations", tags=["Staff workspace"])

    @router.get("", response_model=list[SituationRow])
    def list_situations(user=Depends(staff)):
        with transaction() as db:
            rows = db.execute(
                "SELECT id,effective_at,data FROM source_records WHERE org=? AND kind='situation' ORDER BY id",
                (user["org"],),
            ).fetchall()
        return [summary(row, json.loads(row["data"])) for row in rows]

    @router.get("/{situation_id}", response_model=Situation)
    def get_situation(situation_id: str, user=Depends(staff)):
        with transaction() as db:
            row = db.execute(
                "SELECT id,effective_at,data FROM source_records WHERE org=? AND kind='situation' AND id=?",
                (user["org"], situation_id),
            ).fetchone()
            if not row:
                raise Problem(404, "situation_missing", "Scenario not found.")
            item = json.loads(row["data"])
            records = db.execute(
                """SELECT kind,id,effective_at,data FROM source_records
                   WHERE org=? AND (
                     (kind='message' AND json_extract(data,'$.reservation') IN (SELECT value FROM json_each(?)))
                     OR (kind='repair' AND unit IN (SELECT value FROM json_each(?)))
                     OR (kind='reservation' AND id IN (SELECT value FROM json_each(?)))
                   ) ORDER BY effective_at,id""",
                (user["org"], json.dumps(item["reservations"]), json.dumps(item["unitIds"]),
                 json.dumps(item["reservations"])),
            ).fetchall()
        events = []
        for record in records:
            data = json.loads(record["data"])
            if record["kind"] == "message":
                title = "Guest message" if data["direction"] == "inbound" else "Support reply"
                detail = data.get("text") or "Recorded conversation activity"
            elif record["kind"] == "reservation":
                title = "Reservation created"
                detail = " · ".join(filter(None, [data["listing"], data["channel"]]))
            else:
                title = data["name"]
                detail = "Finished maintenance job"
            events.append(HistoryEvent(id=record["id"], kind=record["kind"], timestamp=record["effective_at"],
                                       title=title, detail=detail))
        return Situation(**summary(row, item).model_dump(), brief=item["brief"], events=events)

    return router


def summary(row, item):
    return SituationRow(id=row["id"], title=item["title"], cluster=item["cluster"],
                        units=item["units"], snapshotAt=row["effective_at"])
