# Datastraw Smart Roster Management System — Backend

## AI Integration and Workflow Automation Using n8n

We integrated n8n as a separate workflow orchestration layer to extend the roster management system with AI-assisted operational analysis.

Rather than placing LLM calls directly inside the core scheduling engine, we use Django to communicate with n8n through webhook-based workflows.

### Implemented Workflows

**1. Roster AI Analysis**

- Receives roster information and scheduling conflicts.
- Processes conflict details through an LLM.
- Generates explanations and operational insights.
- Helps managers understand scheduling issues.

**2. Leave AI Analysis**

- Handles leave-related analysis.
- Evaluates the operational implications of employee unavailability.
- Supports understanding potential staffing and coverage issues.

**3. Monthly AI Report**

- Processes monthly roster information.
- Generates summarized operational insights.
- Helps managers review staffing and scheduling performance.

### Technology

- n8n for workflow orchestration.
- gpt-oss-20b as the configured language model.
- Django webhooks for backend-to-workflow communication.
- PostgreSQL for persistent application data.

### Why n8n?

We chose n8n because it allows us to separate automation workflows from core application logic.

This makes workflows easier to modify, extend and monitor without tightly coupling AI functionality to the scheduling engine.

Most importantly, AI is an assistance layer. It does not independently assign employees, override scheduling constraints or approve leave.

Django + DRF backend for the roster plan. Roster generation and validation are
fully deterministic Python; n8n/AI is optional and fails gracefully.

## Local setup

```bash
python -m venv .venv
source .venv/Scripts/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                 # SQLite works with no DATABASE_URL
python manage.py migrate
python manage.py seed_demo           # --reset to rebuild the demo data
python manage.py createsuperuser
python manage.py runserver 127.0.0.1:8000
```

Demo data: 4 pods, 34 employees, 10 brands (8 single-resource, 2 with
overlapping CS/NDR processes), 3 operating calendars plus a custom one,
public holidays, weekly-off rules at pod/brand/employee scope, 5 leaves and 2
comp-offs, pinned to **June 2025**.

## Architecture

```
employees/   Pod, Employee
brands/      OperatingCalendar, Brand, Process, CoverageRule, Shift, Assignment
scheduling/  WeeklyOffRule, PublicHoliday, Leave, CompOff, EmployeeDayStatus,
             Roster, RosterEntry, Conflict
             services/eligibility.py  month snapshot + the 10 eligibility checks
             services/scheduler.py    demand table, greedy allocation, repair pass
             services/validator.py    full + incremental conflict detection
             services/changes.py      unavailability, gap suggestions, resolution
automation/  AutomationEvent outbox + n8n client (optional)
```

Flow: `POST /api/rosters/generate/` → allocation → full validation → conflicts
persisted. Manual edits and applied resolutions write `is_manual_override=True`
entries and revalidate only the affected date.

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health/` | Render health check |
| POST | `/api/rosters/generate/` | `{year, month, discard_overrides?}` |
| GET | `/api/rosters/` | Roster list with entry/conflict counts |
| GET | `/api/rosters/:id/entries/?view=…&id=…` | company / pod / brand / process / employee |
| PATCH | `/api/rosters/:id/entries/:entry_id/` | Manual edit + incremental revalidation |
| POST | `/api/rosters/:id/validate/` | Full revalidation |
| GET | `/api/rosters/:id/conflicts/?severity=&resolved=` | Conflict list |
| POST | `/api/rosters/:id/conflicts/:cid/explain/` | n8n AI explanation (degrades) |
| POST | `/api/rosters/:id/publish/` | Blocked while mandatory conflicts are open |
| GET | `/api/rosters/:id/export/?format=csv` | CSV download |
| GET | `/api/rosters/:id/suggestions/?date=&process=` | Gap resolution candidates |
| POST | `/api/rosters/:id/apply-resolution/` | Apply a resolution and revalidate |
| POST | `/api/employees/:id/unavailability/` | Post-generation change flow |

Master data is exposed as DRF viewsets at `/api/employees/`, `/api/pods/`,
`/api/calendars/`, `/api/brands/`, `/api/processes/`, `/api/coverage-rules/`,
`/api/shifts/`, `/api/assignments/`, `/api/weekly-off-rules/`, `/api/holidays/`,
`/api/leaves/`, `/api/comp-offs/`, `/api/day-statuses/`.

## Tests

```bash
pytest
```

## Database: Neon Postgres

Production runs on Neon; the DATABASE_URL is supplied by the environment, not by
Render.

1. Create a Neon project and copy its connection string.
2. Use the **direct** host (no `-pooler`) for the app URL so migrations and the
   seed command run without PgBouncer transaction-mode restrictions. If you must
   use the pooled host, set `DISABLE_SERVER_SIDE_CURSORS=True` in the Django
   database options before switching.
3. Keep `?sslmode=require` on the URL; Django parses it into the psycopg options.
4. Percent-encode special characters in the password (`@` -> `%40`).

For local development against Neon, put the same string in `.env` as
`DATABASE_URL`; with it absent, SQLite is used.

## Deploy to Render

`render.yaml` defines only the web service; Postgres lives on Neon. In the
Render dashboard set `DATABASE_URL` (the Neon string), `ALLOWED_HOSTS`,
`CORS_ALLOWED_ORIGINS` and `CSRF_TRUSTED_ORIGINS`, and optionally
`N8N_BASE_URL`. `SECRET_KEY` is generated by Render. The build command runs
`collectstatic`, `migrate` and the idempotent `seed_demo`, so the first deploy
provisions the schema and demo data on Neon.
