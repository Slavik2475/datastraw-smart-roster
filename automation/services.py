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
DEFAULT_EXPLAINER_PATH = "/webhook/roster-ai-analysis"
DEFAULT_LEAVE_PATH = "/webhook/roster-ai-leave-analysis"
DEFAULT_MONTHLY_REPORT_PATH = "/webhook/roster-ai-monthly-report"

# A 5xx means the workflow ran and failed (usually an AI node), so one retry.
MAX_ATTEMPTS = 2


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

    body = ""
    for attempt in range(MAX_ATTEMPTS):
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
            break
        except urllib.error.HTTPError as exc:
            # 5xx comes from the workflow itself (an AI node hiccup); retry once.
            retryable = exc.code >= 500 and attempt < MAX_ATTEMPTS - 1
            logger.warning(
                "n8n %s webhook returned %s%s",
                kind,
                exc.code,
                "; retrying" if retryable else "",
            )
            event.status = AutomationEvent.FAILED
            event.last_error = str(exc)
            if not retryable:
                break
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            logger.warning("n8n %s webhook failed: %s", kind, exc)
            event.status = AutomationEvent.FAILED
            event.last_error = str(exc)
            break
    if event.status == AutomationEvent.SENT and body:
        try:
            event.response = json.loads(body)
        except json.JSONDecodeError:
            event.response = {"text": body}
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


def _analyze(kind, payload, path, key):
    """POST an analysis payload and return n8n's ``key`` block, never raising."""
    if not is_configured():
        return {
            "available": False,
            "detail": "n8n is not configured; AI analysis is unavailable.",
        }

    event = post(kind, payload, path=path)
    if event.status != AutomationEvent.SENT:
        return {
            "available": False,
            "event": event.id,
            "detail": "n8n is unreachable; try again when the tunnel is up.",
        }

    response = event.response if isinstance(event.response, dict) else {}
    result = response.get(key)
    if not isinstance(result, dict) or not result:
        return {
            "available": False,
            "event": event.id,
            "detail": f"n8n returned no {key}.",
        }

    return {"available": True, "event": event.id, key: result}


def explain_roster_conflicts(roster):
    """Send the roster's open conflicts to the Conflict Explainer workflow."""
    from .payloads import roster_analysis_payload

    return _analyze(
        "roster.conflict_explainer",
        roster_analysis_payload(roster),
        getattr(settings, "N8N_EXPLAINER_PATH", None) or DEFAULT_EXPLAINER_PATH,
        "analysis",
    )


def analyze_leave_impact(leave, *, reason="", leave_type=None):
    """Send a leave request's impact to n8n and return its analysis block."""
    from .payloads import leave_impact_payload

    return _analyze(
        "leave.ai_analysis",
        leave_impact_payload(leave, reason=reason, leave_type=leave_type),
        getattr(settings, "N8N_LEAVE_PATH", None) or DEFAULT_LEAVE_PATH,
        "analysis",
    )


def analyze_month(roster):
    """Send a month's operations summary to n8n and return its report block."""
    from .payloads import monthly_report_payload

    return _analyze(
        "roster.monthly_report",
        monthly_report_payload(roster),
        getattr(settings, "N8N_MONTHLY_REPORT_PATH", None)
        or DEFAULT_MONTHLY_REPORT_PATH,
        "report",
    )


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
