# Webify API

Backend for Webify, a SaaS platform for building personal websites. This first
stage is the platform's own user management, built on the same architecture
as `bwin_apis`:

- **Accounts** - users who sign in with an email address or a phone number,
  Google/Facebook identities linked to them, optional profile details.
- **Sessions** - JWT access tokens, rotating refresh tokens with reuse
  detection, per-device sign-out, password reset by emailed code or link.
- **Roles and permissions** - five system roles, `resource.action` permission
  codes granted at a data scope (`own`, `assigned`, `all`), rank rules so no
  one manages an account or role above their own.
- **Translations** - every message and label the API sends comes from the
  `translations` table, in English or Bengali.
- **Activity log** - an append-only audit trail, readable in either language.

Stack: FastAPI, async SQLAlchemy 2.0 with psycopg 3, Alembic, PostgreSQL,
Pydantic 2, Python 3.14.

## Getting started

```powershell
py -3.14 -m venv .venv
.venv\Scripts\python -m pip install -r requirements/dev.txt -c requirements/constraints.txt

copy .env.example .env        # then set POSTGRES_PASSWORD and SECRET_KEY
```

Create the database named by `POSTGRES_DB` (default `webifydb`), then:

```powershell
.venv\Scripts\python -m alembic upgrade head   # tables, system roles, permissions, grants
.venv\Scripts\python -m scripts.seed           # translations and demo accounts
.venv\Scripts\python -m app --reload           # http://127.0.0.1:8000/docs
```

`python -m app` serves on `HOST` and `PORT` from `.env`. On Windows, prefer it
to calling `uvicorn` directly: psycopg's async mode cannot run on the event
loop uvicorn picks on Windows without `--reload`, and `python -m app` pins the
right one. (`uvicorn app.main:app --loop asyncio:SelectorEventLoop` is the
equivalent.) Linux servers are unaffected.

### Demo accounts

`python -m scripts.seed` creates these, all with the password
`WebifyDemo#2026`. Sign in with the email or the phone number.

| Account                             | Role(s)                   | Notes                     |
| ----------------------------------- | ------------------------- | ------------------------- |
| `superadmin@webify.example.com`     | super-admin               | every permission          |
| `admin@webify.example.com`          | admin                     |                           |
| `support@webify.example.com`        | support                   | prefers Bengali           |
| `editor@webify.example.com`         | content-editor            | prefers Bengali           |
| `customer@webify.example.com`       | customer                  |                           |
| `support.editor@webify.example.com` | support, content-editor   | two roles at once         |
| `google.user@webify.example.com`    | customer                  | Google only, no password  |
| `pending@webify.example.com`        | customer                  | not yet verified          |
| `suspended@webify.example.com`      | customer                  | cannot sign in            |

The seed refuses to run when `ENVIRONMENT=production` unless given `--force`,
so these well-known passwords never reach a live system by accident.
`python -m scripts.seed --skip users` applies only the reference data.

## Translations

No user-facing text is hard-coded. The code passes a key and parameters -
`Message("users.email_taken", email=...)` - and the text is looked up when the
response is written, in the request's language:

1. the `translations` table, in the request language;
2. the table, in the default language (`en`);
3. the locale files `app/locales/en.json` and `bn.json`, in the same order;
4. the key itself.

The language comes from `?lang=bn`, then `Accept-Language`, then `en`.

- **The table is the authority.** At startup, and on `python -m scripts.seed`,
  every locale-file key the table lacks is inserted. Existing rows are never
  overwritten, so an edit made through the API survives every deploy.
  `POST /api/v1/translations/import` overwrites deliberately.
- **Edits apply at once.** A change through `/api/v1/translations/entries`
  updates the process's cache as soon as it is committed. Other processes
  reload within `TRANSLATION_CACHE_TTL_SECONDS` (default 60).
- **Front ends** read the same rows from the public
  `GET /api/v1/translations?lang=bn`.
- **Records have labels too.** Role names and descriptions live under
  `labels.role.<slug>.*`, permission names are assembled from
  `labels.permission_action.*`, `labels.permission_resource.*` and the
  `labels.permission_name` template, and statuses, scopes, devices and
  activity types all have `labels.*` keys. Creating or renaming a role
  writes the request language's label; the row's own column keeps the
  default-language text.
- **Validation errors** map to `validation.<pydantic error type>`, with the
  error's context as parameters (`{min_length}`), falling back to
  `validation.invalid`.
- **Activity entries** store the key and parameters next to a
  default-language rendering, so each reader sees them in their own language
  while the `description` column stays readable in SQL.

To add a message, put the key in both locale files and use it. The tests in
`tests/unit/test_locales.py` fail when code uses a key the files lack, when a
language is missing a key, or when a placeholder is never given a value.

## Project layout

```
app/
  core/          settings, database, security, i18n, translation catalog, errors
  shared/        base repository, response envelope, data-scope enforcement
  modules/       one package per feature:
    auth/          sign-in, sessions, devices, password reset
    users/         accounts, identities, roles held, profile details
    roles/         roles and the rank policy
    permissions/   permission codes and role grants
    translations/  the translations table and its API
    activity_logs/ the audit trail
  api/v1/        the router every module mounts on
  locales/       en.json, bn.json - seed text for the translations table
alembic/         migrations: five schema revisions, one data revision
scripts/seed/    python -m scripts.seed
tests/
  unit/          rules in isolation, no database
  integration/   the real API against webifydb_test
```

Each module has `models/`, `repositories/` (queries, flush only), `services/`
(business rules, commit), `schemas/`, `routers/`, and `permissions.py`. Every
route declares its access - a permission code, `public()` or `own_account()` -
and `tests/unit/test_route_access.py` fails on one that does not.

The `permissions` table follows the routes. At startup, a code a new route
uses is created and granted to super-admin, and a built-in permission that no
route uses any more is deleted with its grants. Permissions created through
`POST /permissions` are never removed automatically.

## Database

| Table                   | Holds                                                    |
| ----------------------- | -------------------------------------------------------- |
| `users`                 | accounts; soft-deleted                                   |
| `user_identities`       | Google/Facebook sign-ins linked to an account            |
| `user_details`          | optional profile: address, work, education, links        |
| `user_roles`            | roles each account holds                                 |
| `user_devices`          | devices an account signed in on                          |
| `roles`                 | roles, with a level 0-100; soft-deleted                  |
| `permissions`           | `resource.action` codes                                  |
| `role_permissions`      | grants, each at a data scope                             |
| `refresh_tokens`        | hashed refresh tokens and why each was revoked           |
| `password_reset_tokens` | hashed reset links and one-time codes                    |
| `translations`          | every message and label, per key and language            |
| `activity_logs`         | the audit trail                                          |
| `alembic_version`       | the applied migration                                    |

Change a model, then `python -m alembic revision --autogenerate -m "..."`,
read the result, and `python -m alembic check` to confirm nothing is left.

## Tests

```powershell
.venv\Scripts\python -m pytest              # everything, about 2.5 minutes
.venv\Scripts\python -m pytest tests/unit   # no database, about 10 seconds
.venv\Scripts\python -m pytest --cov        # with coverage of app/
```

- **`tests/unit`** tests rules in isolation: policy, validation, i18n,
  locale files and migration scripts. Any database connection is refused.
- **`tests/integration`** calls the real API. The suite migrates and seeds
  its own database, `webifydb_test`, which it creates on the first run. Set
  `TEST_POSTGRES_DB` to use another (one per parallel run). It refuses to run
  against `webifydb`.
- **Endpoint gate.** A full integration run ends with
  `test_endpoint_coverage.py`, which fails if any endpoint never got a
  successful response from a test.
- **Coverage floor.** `pytest --cov` fails below the `fail_under` set in
  `pyproject.toml`.

Git hooks run the checks automatically once installed:

```powershell
.venv\Scripts\python -m pre_commit install
```

- **On commit:** file hygiene, ruff, black and the unit tests.
- **On push:** the whole suite with coverage.

## Windows notes

- **Smart App Control** sometimes blocks a native wheel it has not seen before
  ("An Application Control policy has blocked this file"). Installing with
  `-c requirements/constraints.txt` gets the builds this project was verified
  with. A block on a file that loaded before is usually transient; retry.
- `sitecustomize.py` selects the event loop psycopg needs. The test suite and
  the seed command import it themselves, so no `PYTHONPATH` is required.
