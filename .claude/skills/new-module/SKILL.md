---
name: new-module
description: Checklist for adding a feature module (new tables, endpoints, permissions) to the Webify API, e.g. sites, pages, media. Use when creating a new app/modules/<name> package or a new resource with its own permission codes.
---

# Adding a module to webify_apis

Copy the shape of an existing module. `app/modules/roles` is the smallest
complete one. The steps below cover the wiring that copying the folder does
not bring along. CLAUDE.md explains each rule.

## 1. Package

Create `app/modules/<name>/`:

- **`models/`**: `Base` subclasses, re-exported from `models/__init__.py`.
  `alembic/env.py` finds them by package, so no other registration is needed.
- **`repositories/`**: extend `BaseRepository`; flush only.
- **`schemas/`**: Pydantic models.
- **`services/`**: commit, record activity, and raise `AppException`s that
  carry `Message`s.
- **`routers/`**: export `router` from `routers/__init__.py`.
- **`permissions.py`**: a `StrEnum` of codes plus `can_<action>()`
  dependencies; see `app/modules/roles/permissions.py`.
- **`constants.py`**: when needed.

Mount the router in `app/api/v1/router.py`.

Reuse what is shared rather than copying it from bwin:

- **Custom fields.** Use `app/shared/custom_fields`: give the record its
  own `<owner>_custom_fields` table with the columns of
  `CategoryCustomField`, a `delete-orphan` relationship, and
  `resolve_custom_fields()` to check a submitted set.
- **Files.** Every file lives in the media library (`app/modules/media`),
  unless only some people may see it: the library is served publicly.
  Private files (a support ticket's attachments) go under
  `PRIVATE_UPLOAD_DIR`, checked by `FileUploadService` and served by an
  access-checked route; see `app/modules/support/services/attachment.py`.
  - **Referring to a file.** Store a `media_files` id with an `ondelete`
    action, not a URL.
  - **Choosing files.** Resolve submitted ids with `MediaPicker`, passing
    `accept=` for the kinds you take.
  - **Uploading for the record.** A route that uploads for the record calls
    `MediaService.add_upload()`, then `discard_pending()` on failure or
    `publish()` after the commit. Guard it with `media.create` as well.
  - **Usage.** Add the record's query to `app/modules/media/usage.py`, so a
    file it uses cannot be trashed. On restore, let go of files trashed
    meanwhile.
  - **Responses.** Render files with `MediaBrief` (admin) or
    `MediaPublicRead` (website). Don't delete bytes yourself.
- **Orphan deletes.** A parent that saves children through
  `delete-orphan` reloads with `populate_existing` before rendering them;
  see `GalleryRepository.reload`.

## 2. Permissions (`app/modules/permissions/constants.py`)

- **Resource and actions.** Add the resource to `PermissionResource`. Add
  any new verb to `PermissionAction`. Add its actions to
  `SYSTEM_PERMISSIONS`.
- **Default grants.** Decide them in `DEFAULT_ROLE_PERMISSIONS`. These
  apply only to fresh databases, and only to roles with no grants yet.
- **Ownership.** If the resource has a notion of "own" records, register its
  model in `app/shared/access/registry.py`; otherwise it can only be granted
  at `all`.
- **Every route declares access:** a `can_*()` dependency, `public()` or
  `own_account()`.
- **Website reads** go in their own router under `/public/<name>`, marked
  `public()`, GET only, and return only what any visitor may see. See
  `app/modules/categories/routers/public.py`.

## 3. Translations (both `app/locales/en.json` and `bn.json`)

The files are nested JSON: `a.b.c` is `{"a": {"b": {"c": ...}}}`.

- **Not-found noun.** Add `resources.<model>`, the noun that
  `NotFoundException` uses for each new model.
- **Labels.** Add `labels.permission_resource.<resource>` and
  `labels.permission_group.<resource>`, plus
  `labels.permission_action.<verb>` for each new verb.
- **Descriptions.** Add `labels.permission.<resource>.<action>.description`
  for each new code.
- **Messages.** Add every `Message("<name>.…")` key the module uses,
  including success messages and errors.
- **Activity.** If the module writes activity, add
  `labels.activity_module.<name>` and the `activity.<name>.*` description
  keys.
- **Enums.** Add `labels.<enum>.<value>` for any enum shown to users.
- **Records with translated names** (like roles and categories). Keep their
  text under `labels.<model>.<slug_with_underscores>.*`. Write it with
  `LabelWriter`: `write()` on create and update, `move_prefix()` when the
  slug changes, and `publish()` after the commit. A soft-deleted record
  keeps its labels for a restore; call `remove_prefix()` only on a hard
  delete. See `app/modules/categories/services/category_type.py`.

`tests/unit/test_locales.py` lists anything missing.

## 4. Activity log

- **Module enum.** Add the module to `ActivityModule` in
  `app/modules/activity_logs/models/activity_log.py`.
- **Service.** In the service, use
  `self.activity = ActivityLogService(session, ActivityModule.<NAME>)`.
- **Stored labels.** A parameter naming a record with its own label is
  stored as a `Message.label(...)`, not as rendered text.

## 5. Migrations

- **Schema.** Run `.venv\Scripts\python -m alembic revision --autogenerate -m "create <name> tables"`,
  read the file, and keep one concern per revision.
- **Grants for existing databases.** If existing roles must receive the new
  permissions, add a separate data migration. Copy its constants into the
  migration rather than importing them from `app`. At startup the new codes
  are created and granted only to super-admin. The categories one,
  `..._seed_category_permissions_and_grants.py`, is the model.
- **Check.** Run `upgrade head`, then `alembic check`.
- **Removing an endpoint.** If no other route uses its code, remove the code
  from `SYSTEM_PERMISSIONS`, from the default grants and from the locale
  files. The next start then deletes the permission from the database, with
  every role's grant of it. The unit tests list anything left behind.

## 6. Tests

Write them with the code, not after it.

- **Unit tests (`tests/unit/test_<name>_*.py`).** Cover the module's rules
  without a database:
  - service rules, with a fake repository (`AsyncMock`) as in
    `tests/unit/test_role_service.py`;
  - validators and pure helpers, called directly.

  Build models with `tests/unit/factories.py`. Check refusals with
  `helpers.raises_message(SomeException, "module.key")`.
- **Integration tests (`tests/integration/test_<name>.py`).** For every
  endpoint, test:
  - the success path;
  - a 403 for a role without the permission;
  - a validation error;
  - a response in Bengali (`?lang=bn`).

  `test_endpoint_coverage.py` fails the full run for any endpoint that no
  test called successfully.
- **Test data.** Give it a `qa-` (or `qa_`) prefix so it can be told apart
  and removed. Clean it up in fixtures.

## 7. Done when these pass

```powershell
.venv\Scripts\python -m ruff check .
.venv\Scripts\python -m black --check .
.venv\Scripts\python -m alembic check
.venv\Scripts\python -m pytest --cov
```

In Claude Code, the Stop hook runs the suite on its own when the turn ends,
and blocks while it fails.

Update the README's database table and layout sections.
