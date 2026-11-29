import json
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.intelligence import streamed_rag_json
from app.main import app

from test_staff_proposals import BROWSER, S01, imported, login


def test_copilot_stream_decodes_partial_and_finishes(imported):
    chunks = [
        SimpleNamespace(text='{"reply":"The boiler'),
        SimpleNamespace(text=' still needs a part.","citationIds":[]}'),
    ]
    seen = []
    assert json.loads(streamed_rag_json(chunks, seen.append))["reply"] == seen[-1]
    assert seen == ["The boiler", "The boiler still needs a part."]

    with TestClient(app) as staff:
        login(staff, "staff")
        headers = {**BROWSER, "Accept": "application/x-ndjson"}
        response = staff.post("/api/ops/agent/chat", headers=headers, json={"message": "What is the repair status?"})
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/x-ndjson")
        result = json.loads(response.text.splitlines()[-1])
        assert result["type"] == "done" and result["data"]["reply"]
        file = {"name": "repair.txt", "mimeType": "text/plain", "data": "%%%"}
        invalid = staff.post("/api/ops/agent/chat", headers=headers, json={"message": "Look at this file", "attachments": [file]})
        assert invalid.status_code == 422
        file["data"] = "YQ=="
        unconfigured = staff.post("/api/ops/agent/chat", headers=headers, json={"message": "Look at this file", "attachments": [file]})
        assert unconfigured.status_code == 503


def test_ticket_actions_update_situation_and_keep_deletion_audit(imported):
    with TestClient(app) as guest, TestClient(app) as staff:
        login(guest, "guest", S01)
        login(staff, "staff")
        created = guest.post("/api/guest/cases", headers=BROWSER, json={
            "requestId": "map-voice-case", "issueType": "heating", "text": "Heating still off after a reset.",
        })
        assert created.status_code == 201
        path = "/api/ops/cases/" + created.json()["caseId"]

        def act(kind, data, expected=None):
            version = staff.get(path).json()["version"] if expected is None else expected
            return staff.post(path + "/actions", headers=BROWSER, json={
                "type": kind, "data": data, "requestId": f"map-voice-{kind}-{version}", "expectedVersion": version,
            })

        due = "2027-01-01T10:00:00Z"
        assert act("create_work", {
            "kind": "Replace radiator valve", "scope": "unit", "ownerTeam": "Maintenance", "dueAt": due,
        }).status_code == 202
        item = staff.get(path).json()
        work = next(work for work in item["workItems"] if work["kind"] == "Replace radiator valve")
        assert act("update_work", {
            "workId": work["workId"], "status": "waiting", "ownerTeam": "Maintenance", "dueAt": due, "evidenceIds": [],
        }).status_code == 202
        proposals = staff.post(path + "/proposals", headers=BROWSER, json={
            "instruction": "Delete Replace radiator valve because it duplicates the contractor ticket.",
        })
        assert proposals.status_code == 200
        proposed = proposals.json()["proposals"][0]
        assert proposed["actionType"] == "delete_work" and proposed["data"]["workId"] == work["workId"]
        assert any(entry["workId"] == work["workId"] for entry in staff.get(path).json()["workItems"])
        removal = {"workId": work["workId"], "reason": "Duplicate of the contractor ticket."}
        assert act("delete_work", removal, expected=item["version"]).status_code == 409
        assert act("delete_work", removal).status_code == 202
        latest = staff.get(path).json()
        assert latest["status"] != "closed"
        assert not any(entry["workId"] == work["workId"] for entry in latest["workItems"])

        situation = staff.get("/api/ops/situations/S01")
        assert situation.status_code == 200
        activity = {entry["title"]: entry for entry in situation.json()["events"]}
        assert "Ticket created: Replace radiator valve" in activity
        assert "Ticket updated: Replace radiator valve" in activity
        assert activity["Ticket deleted: Replace radiator valve"]["detail"] == removal["reason"]


def test_staff_approves_new_unit_case_without_guest_reservation(imported):
    from app.intelligence import _draft_chat_ticket
    from app.store import transaction

    with transaction() as db:
        unit = db.execute(
            "SELECT json_extract(data, '$.unitIds[0]') FROM source_records WHERE kind='situation' AND id='S10'"
        ).fetchone()[0]
    with TestClient(app) as staff, TestClient(app) as guest:
        login(staff, "staff")
        login(guest, "guest", S01)
        draft = _draft_chat_ticket({
            "actionType": "create_work", "caseId": None, "newUnitId": unit,
            "kind": "Review police fine", "ownerTeam": "Finance", "detail": "Police called about noise.",
        }, {}, {unit: "Hofgarten Penthouse"})
        assert draft["newUnitId"] == unit
        assert not staff.get("/api/ops/cases").json()["items"]
        body = {"requestId": "approve-new-unit-case", "unitId": unit, "ticket": draft["proposal"]["data"]}
        assert guest.post("/api/ops/cases", headers=BROWSER, json=body).status_code == 403
        created = staff.post("/api/ops/cases", headers=BROWSER, json=body)
        assert created.status_code == 201, created.text
        case = created.json()
        assert case["workItems"][0]["ownerTeam"] == "Finance"
        assert case["workItems"][0]["scopeId"] == unit
        assert staff.post("/api/ops/cases", headers=BROWSER, json=body).json()["caseId"] == case["caseId"]
        situation = staff.get("/api/ops/situations/S10").json()
        assert any(event["title"] == "Ticket created: Review police fine" for event in situation["events"])
        assert guest.get("/api/guest/cases/" + case["caseId"]).status_code == 404
        work = case["workItems"][0]
        path = "/api/ops/cases/" + case["caseId"]
        completed = staff.post(path + "/actions", headers=BROWSER, json={
            "type": "update_work", "requestId": "complete-finance-ticket", "expectedVersion": case["version"],
            "data": {"workId": work["workId"], "status": "done", "ownerTeam": "Finance",
                     "dueAt": work["dueAt"], "evidenceIds": []},
        })
        assert completed.status_code == 202, completed.text
        assert staff.get(path).json()["status"] == "closed"
