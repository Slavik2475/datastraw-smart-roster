"""Minimal n8n client.

The backend never depends on n8n: every call records an AutomationEvent and,
when the tunnel or workflow is unreachable, returns an "unavailable" result
instead of raising. Only the minimum data needed for the workflow is sent.
"""
import json
import logging
import urllib.error
import urllib.request

from django.conf import settings

from .models import AutomationEvent

logger = logging.getLogger(__name__)

DEFAULT_EVENT_PATH = "/webhook/roster-events"
DEFAULT_EXPLAIN_PATH = "/webhook/conflict-explain"
DEFAULT_ANALYSIS_PATH = "/webhook/roster-ai-analysis"


def is_configured():
    return bool(settings.N8N_BASE_URL)


def post(kind, payload, path=DEFAULT_EVENT_PATH):
    """POST a payload to n8n, recording the outcome in AutomationEvent."""
    target = f"{settings.N8N_BASE_URL}{path}" if settings.N8N_BASE_URL else ""
    event = AutomationEvent.objects.create(
        kind=kind,
        payload=payload,
        target_url=target,
        status=AutomationEvent.PENDING if target else AutomationEvent.SKIPPED,
    )
    if not target:
        return event

    event.attempts += 1
    request = urllib.request.Request(
        target,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=settings.N8N_TIMEOUT) as response:
            body = response.read().decode("utf-8").strip()
        event.status = AutomationEvent.SENT
        if body:
            try:
                event.response = json.loads(body)
            except json.JSONDecodeError:
                event.response = {"text": body}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        logger.warning("n8n %s webhook failed: %s", kind, exc)
        event.status = AutomationEvent.FAILED
        event.last_error = str(exc)
    event.save()
    return event


def notify_roster_generated(roster):
    from scheduling.models import Conflict

    counts = {
        "entries": roster.entries.count(),
        "conflicts": roster.conflicts.count(),
        "mandatory_conflicts": roster.conflicts.filter(
            severity=Conflict.MANDATORY, resolved=False
        ).count(),
    }
    return post(
        "roster.generated",
        {
            "roster_id": roster.id,
            "year": roster.year,
            "month": roster.month,
            "version": roster.version,
            "counts": counts,
            "url": f"/api/rosters/{roster.id}/",
        },
    )


def explain_conflict(conflict):
    """Send a structured conflict to n8n for a plain-language explanation."""
    if not is_configured():
        return {
            "available": False,
            "detail": "n8n is not configured; AI explanations are unavailable.",
        }

    event = post(
        "conflict.explain",
        {
            "conflict_id": conflict.id,
            "date": conflict.date.isoformat(),
            "code": conflict.code,
            "severity": conflict.severity,
            "message": conflict.message,
            "brand": conflict.brand.name if conflict.brand else None,
            "process": conflict.process.name if conflict.process else None,
            "employee": conflict.employee.name if conflict.employee else None,
        },
        path=DEFAULT_EXPLAIN_PATH,
    )
    if event.status != AutomationEvent.SENT:
        return {
            "available": False,
            "detail": "n8n is unreachable; try again when the tunnel is up.",
        }

    response = event.response if isinstance(event.response, dict) else {}
    explanation = (
        response.get("explanation")
        or response.get("text")
        or response.get("output")
        or ""
    )
    if not explanation:
        return {"available": False, "detail": "n8n returned no explanation."}

    conflict.ai_explanation = str(explanation)
    conflict.save(update_fields=["ai_explanation"])
    return {"available": True, "explanation": conflict.ai_explanation}


def build_analysis_payload(roster):
    """Build the roster-ai-analysis input contract for a roster."""
    conflicts = []
    for conflict in (
        roster.conflicts.filter(resolved=False)
        .select_related("employee", "process")
        .order_by("date", "severity", "code")
    ):
        item = {"type": conflict.code}
        if conflict.employee_id:
            item["employee"] = conflict.employee.name
        if conflict.process_id:
            item["process"] = conflict.process.name
        item["date"] = conflict.date.isoformat()
        item["description"] = conflict.message
        conflicts.append(item)
    return {
        "roster_id": roster.id,
        "month": roster.month,
        "year": roster.year,
        "conflicts": conflicts,
    }


def analyze_roster(roster):
    """Send the roster's open conflicts to n8n and return its analysis block."""
    if not is_configured():
        return {
            "available": False,
            "detail": "n8n is not configured; AI analysis is unavailable.",
        }

    event = post(
        "roster.ai_analysis",
        build_analysis_payload(roster),
        path=getattr(settings, "N8N_ANALYSIS_PATH", None) or DEFAULT_ANALYSIS_PATH,
    )
    if event.status != AutomationEvent.SENT:
        return {
            "available": False,
            "event": event.id,
            "detail": "n8n is unreachable; try again when the tunnel is up.",
        }

    response = event.response if isinstance(event.response, dict) else {}
    analysis = response.get("analysis")
    if not isinstance(analysis, dict) or not analysis:
        return {
            "available": False,
            "event": event.id,
            "detail": "n8n returned no analysis.",
        }

    return {"available": True, "event": event.id, "analysis": analysis}


def send_summary(roster):
    return post(
        "roster.summary",
        {
            "roster_id": roster.id,
            "year": roster.year,
            "month": roster.month,
            "status": roster.status,
        },
    )
