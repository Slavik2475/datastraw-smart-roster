from datetime import date

import pytest
from rest_framework.test import APIClient

from brands.models import OperatingCalendar
from scheduling.models import Conflict, Roster, RosterEntry
from scheduling.services.changes import apply_resolution, mark_unavailable, suggest_resolutions
from scheduling.services.scheduler import generate_roster

from .conftest import TUESDAY, make_assignment, make_brand, make_employee, make_process, make_shift


@pytest.fixture
def api():
    return APIClient()


@pytest.fixture
def happy_world(calendar_365):
    brand = make_brand("API Co", calendar_365)
    process = make_process(brand)
    make_shift(process)
    employees = [make_employee(f"API {index}") for index in range(3)]
    for employee in employees:
        make_assignment(employee, brand, process)
    return brand, process, employees


@pytest.mark.django_db
def test_health(api):
    response = api.get("/api/health/")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_generate_and_list_entries(api, happy_world):
    response = api.post("/api/rosters/generate/", {"year": 2025, "month": 6}, format="json")
    assert response.status_code == 201, response.content
    roster_id = response.json()["id"]

    entries = api.get(f"/api/rosters/{roster_id}/entries/?view=company")
    assert entries.status_code == 200
    assert len(entries.json()) > 0

    employee_id = happy_world[2][0].id
    filtered = api.get(
        f"/api/rosters/{roster_id}/entries/?view=employee&id={employee_id}"
    )
    assert filtered.status_code == 200
    assert all(row["employee"] == employee_id for row in filtered.json())


def test_manual_edit_rejects_ineligible_and_accepts_valid(api, happy_world):
    brand, process, employees = happy_world
    roster = generate_roster(2025, 6)
    entry = roster.entries.filter(status=RosterEntry.WORKING, date=TUESDAY).first()

    from scheduling.models import Leave

    Leave.objects.create(
        employee=employees[2],
        start_date=entry.date,
        end_date=entry.date,
        status=Leave.APPROVED,
    )
    response = api.patch(
        f"/api/rosters/{roster.id}/entries/{entry.id}/",
        {"employee": employees[2].id, "status": "WORKING", "process": process.id},
        format="json",
    )
    assert response.status_code == 400
    assert "leave" in response.json()["reasons"]

    other = next(
        candidate
        for candidate in employees
        if candidate.id != entry.employee_id and candidate.id != employees[2].id
    )
    valid = api.patch(
        f"/api/rosters/{roster.id}/entries/{entry.id}/",
        {"employee": other.id, "status": "WORKING", "process": process.id},
        format="json",
    )
    assert valid.status_code == 200, valid.content
    assert valid.json()["entry"]["employee"] == other.id
    assert valid.json()["entry"]["is_manual_override"] is True


def test_publish_blocks_on_mandatory_conflicts(api, calendar_365):
    brand = make_brand("Publish Co", calendar_365)
    process = make_process(brand, default_min_staff=2)
    make_shift(process)
    employee = make_employee("Publish Worker")
    make_assignment(employee, brand, process)

    api.post("/api/rosters/generate/", {"year": 2025, "month": 6}, format="json")
    roster = Roster.objects.get(year=2025, month=6)
    blocked = api.post(f"/api/rosters/{roster.id}/publish/")
    assert blocked.status_code == 400
    assert blocked.json()["open_mandatory"] > 0

    roster.conflicts.update(resolved=True)
    published = api.post(f"/api/rosters/{roster.id}/publish/")
    assert published.status_code == 200
    assert published.json()["status"] == "PUBLISHED"


def test_export_csv(api, happy_world):
    roster = generate_roster(2025, 6)
    response = api.get(f"/api/rosters/{roster.id}/export/?format=csv")
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/csv")
    body = response.content.decode()
    assert body.splitlines()[0] == "date,employee,brand,process,shift,status,note"


def test_unavailability_marks_gap_and_resolution_fills_it(api, happy_world):
    brand, process, employees = happy_world
    roster = generate_roster(2025, 6)
    entry = roster.entries.filter(
        status=RosterEntry.WORKING, date=TUESDAY
    ).first()
    assert entry is not None
    employee = entry.employee

    response = api.post(
        f"/api/employees/{employee.id}/unavailability/",
        {"start_date": TUESDAY.isoformat(), "end_date": TUESDAY.isoformat()},
        format="json",
    )
    assert response.status_code == 201, response.content
    payload = response.json()
    assert payload["removed_entries"]
    assert payload["gaps"]
    assert payload["gaps"][0]["severity"] == "MANDATORY"

    suggestions = api.get(
        f"/api/rosters/{roster.id}/suggestions/?date={TUESDAY.isoformat()}&process={process.id}"
    )
    assert suggestions.status_code == 200
    candidates = suggestions.json()
    assert candidates
    assert all(candidate["employee"] != employee.id for candidate in candidates)

    replacement = candidates[0]["employee"]
    applied = api.post(
        f"/api/rosters/{roster.id}/apply-resolution/",
        {
            "date": TUESDAY.isoformat(),
            "process": process.id,
            "employee": replacement,
        },
        format="json",
    )
    assert applied.status_code == 200, applied.content
    assert applied.json()["entry"]["is_manual_override"] is True
    assert not roster.conflicts.filter(date=TUESDAY, code=Conflict.COVERAGE_GAP).exists()


def test_weekly_off_swap_suggestion(happy_world):
    brand, process, employees = happy_world
    roster = generate_roster(2025, 6)
    sunday = date(2025, 6, 1)
    suggestions = suggest_resolutions(roster, sunday, process)
    assert isinstance(suggestions, list)


def test_apply_resolution_rejects_ineligible(happy_world):
    brand, process, employees = happy_world
    roster = generate_roster(2025, 6)
    outsider = make_employee("Unassigned Outsider")
    with pytest.raises(ValueError):
        apply_resolution(roster, date(2025, 6, 4), process, outsider)


def test_ai_analysis_sends_contract_and_returns_output(api, happy_world, monkeypatch, settings):
    from automation import services as automation_services
    from automation.models import AutomationEvent

    settings.N8N_BASE_URL = "http://n8n.test"
    settings.N8N_EXPLAINER_PATH = "/webhook/roster-ai-analysis"
    captured = {}

    def fake_post(kind, payload, path=None):
        captured["kind"] = kind
        captured["payload"] = payload
        captured["path"] = path
        return AutomationEvent(
            kind=kind,
            payload=payload,
            status=AutomationEvent.SENT,
            response={
                "success": True,
                "roster_id": payload["roster_id"],
                "analysis": {"summary": "Two issues", "priority": "High"},
            },
        )

    monkeypatch.setattr(automation_services, "post", fake_post)

    brand, process, employees = happy_world
    roster = generate_roster(2025, 6)
    conflict = roster.conflicts.first()
    assert conflict is not None

    response = api.post(f"/api/rosters/{roster.id}/conflict-explainer/")
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["available"] is True
    assert body["analysis"]["priority"] == "High"

    payload = captured["payload"]
    assert captured["path"] == "/webhook/roster-ai-analysis"
    assert payload["roster_id"] == roster.id
    assert payload["month"] == 6 and payload["year"] == 2025
    item = payload["conflicts"][0]
    assert set(item) <= {"type", "employee", "process", "date", "description"}
    assert {"type", "date", "description"} <= set(item)


def test_leave_impact_analysis_sends_contract(api, happy_world, monkeypatch, settings):
    from automation import services as automation_services
    from automation.models import AutomationEvent
    from scheduling.models import Leave

    settings.N8N_BASE_URL = "http://n8n.test"
    settings.N8N_LEAVE_PATH = "/webhook/roster-ai-leave-analysis"
    captured = {}

    def fake_post(kind, payload, path=None):
        captured["payload"] = payload
        captured["path"] = path
        return AutomationEvent(
            kind=kind,
            payload=payload,
            status=AutomationEvent.SENT,
            response={
                "success": True,
                "request_id": payload["request_id"],
                "analysis": {
                    "summary": "Leave affects coverage",
                    "backup_recommendations": [],
                    "uncovered_dates": [],
                    "priority": "High",
                    "manager_review_required": True,
                },
            },
        )

    monkeypatch.setattr(automation_services, "post", fake_post)

    brand, process, employees = happy_world
    roster = generate_roster(2025, 6)
    working = roster.entries.filter(status=RosterEntry.WORKING, date=TUESDAY).first()
    leaver = working.employee
    leave = Leave.objects.create(
        employee=leaver,
        start_date=TUESDAY,
        end_date=TUESDAY,
        status=Leave.APPROVED,
    )

    response = api.post(
        f"/api/leaves/{leave.id}/impact-analysis/",
        {"reason": "Personal work", "type": "CASUAL"},
        format="json",
    )
    assert response.status_code == 200, response.content
    assert response.json()["available"] is True
    assert response.json()["analysis"]["manager_review_required"] is True

    payload = captured["payload"]
    assert captured["path"] == "/webhook/roster-ai-leave-analysis"
    assert payload["request_id"] == leave.id
    assert payload["employee"] == {"id": leaver.id, "name": leaver.name}
    assert payload["leave"] == {
        "start_date": TUESDAY.isoformat(),
        "end_date": TUESDAY.isoformat(),
        "type": "CASUAL",
        "reason": "Personal work",
    }
    assert payload["affected_assignments"]
    assignment = payload["affected_assignments"][0]
    assert set(assignment) == {
        "brand",
        "process",
        "date",
        "shift",
        "required_staff",
        "currently_assigned",
    }
    assert assignment["date"] == TUESDAY.isoformat()
    assert assignment["brand"] == brand.name
    assert assignment["process"] == process.name
    assert all(
        candidate["id"] != leaver.id for candidate in payload["backup_candidates"]
    )


def test_monthly_report_sends_contract(api, happy_world, monkeypatch, settings):
    from automation import services as automation_services
    from automation.models import AutomationEvent

    settings.N8N_BASE_URL = "http://n8n.test"
    captured = {}

    def fake_post(kind, payload, path=None):
        captured["payload"] = payload
        captured["path"] = path
        return AutomationEvent(
            kind=kind,
            payload=payload,
            status=AutomationEvent.SENT,
            response={
                "success": True,
                "report_id": payload["report_id"],
                "month": payload["month"],
                "year": payload["year"],
                "report": {"executive_summary": "Adequate", "overall_status": "OK"},
            },
        )

    monkeypatch.setattr(automation_services, "post", fake_post)

    roster = generate_roster(2025, 6)
    response = api.post(f"/api/rosters/{roster.id}/monthly-report/")
    assert response.status_code == 200, response.content
    assert response.json()["available"] is True
    assert response.json()["report"]["overall_status"] == "OK"

    payload = captured["payload"]
    assert captured["path"] == "/webhook/roster-ai-monthly-report"
    assert payload["report_id"] == roster.id
    assert payload["month"] == 6 and payload["year"] == 2025
    assert payload["total_employees"] == 3
    assert payload["total_assignments"] == (
        payload["completed_assignments"] + payload["unfilled_assignments"]
    )
    assert 0 <= payload["coverage_rate"] <= 100
    assert payload["employee_workload"]
    assert payload["brand_performance"]
    assert all(
        set(row) == {"brand", "required", "assigned", "unfilled"}
        for row in payload["brand_performance"]
    )
    assert all(
        set(row) == {"process", "unfilled"} for row in payload["process_performance"]
    )


def test_ai_analysis_degrades_when_n8n_unconfigured(api, happy_world, settings):
    settings.N8N_BASE_URL = ""
    roster = generate_roster(2025, 6)
    response = api.post(f"/api/rosters/{roster.id}/conflict-explainer/")
    assert response.status_code == 200
    assert response.json()["available"] is False


def test_webhook_retries_once_on_server_error(db, settings, monkeypatch):
    """A failing AI node returns 5xx; one retry usually succeeds."""
    import urllib.error

    from automation import services as automation_services
    from automation.models import AutomationEvent

    settings.N8N_BASE_URL = "http://n8n.test"
    settings.N8N_TIMEOUT = 5
    calls = {"count": 0}

    class FakeResponse:
        def read(self):
            return b'{"success": true, "analysis": {"summary": "ok"}}'

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout=None):
        calls["count"] += 1
        if calls["count"] == 1:
            raise urllib.error.HTTPError(
                "http://n8n.test/webhook/x", 500, "Internal Server Error", {}, None
            )
        return FakeResponse()

    monkeypatch.setattr(automation_services.urllib.request, "urlopen", fake_urlopen)

    event = automation_services.post("test.kind", {"a": 1}, path="/webhook/x")

    assert calls["count"] == 2
    assert event.status == AutomationEvent.SENT
    assert event.attempts == 2
    assert event.response["analysis"]["summary"] == "ok"


def test_mark_unavailable_validates_dates(happy_world):
    brand, process, employees = happy_world
    with pytest.raises(ValueError):
        mark_unavailable(
            employees[0], date(2025, 6, 5), date(2025, 6, 4)
        )
