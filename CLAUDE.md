# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Webify API is the FastAPI backend of a SaaS platform for building personal
websites. The first stage covers user management: accounts, sessions, roles,
permissions, translations and the activity log. It is ported from the sibling
project `../bwin_apis`, an LMS. When unsure how something should be built,
follow bwin's pattern. Leave out its LMS concepts (courses, blogs, enrolments)
and its example text.

## Commands

On Windows, run every tool as `.venv\Scripts\python -m <tool>`. Smart App
Control sometimes blocks the `.exe` launchers in `.venv\Scripts`, but rarely
`python -m`.

```powershell
.venv\Scripts\python -m pip install -r requirements/dev.txt -c requirements/constraints.txt
.venv\Scripts\python -m app --reload                  # http://127.0.0.1:8000/docs
.venv\Scripts\python -m alembic upgrade head
.venv\Scripts\python -m alembic revision --autogenerate -m "create sites table"
.venv\Scripts\python -m alembic check                 # "No new upgrade operations detected"
.venv\Scripts\python -m scripts.seed                  # --list, --only <name>, --skip users
.venv\Scripts\python -m pytest                        # whole suite, unit then integration, about 2.5 minutes
.venv\Scripts\python -m pytest tests/unit             # no database, about 10 seconds
.venv\Scripts\python -m pytest tests/integration/test_roles.py::test_a_role_name_must_be_unique -x
.venv\Scripts\python -m pytest --cov                  # with coverage; fails under the floor in pyproject.toml
.venv\Scripts\python -m ruff check . --fix
.venv\Scripts\python -m black .
```

Work is done when `ruff check .`, `black --check .`, `alembic check` and
`pytest --cov` all pass. A new feature is not done without its tests (see
Tests).

- **Never start the server with plain `uvicorn app.main:app` (no `--reload`)
  on Windows.** It uses the Proactor event loop, which psycopg's async mode
  cannot run on, so every query fails with a 500. `python -m app` pins the
  selector loop.
- **A new entry point must start with `import sitecustomize  # noqa: F401  # isort: skip`.**
  `sitecustomize.py` selects that loop, but Python loads it only when the
  project root is on `PYTHONPATH`. `tests/conftest.py` and
  `scripts/seed/__main__.py` import it themselves, and any new script or
  entry point must too.
- **Tests run against a real database, `webifydb_test`.** The suite creates
  it on the first run, migrates it and seeds it. It refuses to run against
  `webifydb`. Set `TEST_POSTGRES_DB` to give a parallel run its own database.
- **`.env` holds the Postgres password and `SECRET_KEY`.** Never print it or
  commit it. `.env.example` documents every setting.
- **Dependencies.** SQLAlchemy is pinned to `<2.1` because Smart App Control
  blocks 2.1's compiled modules, which have no pure-Python fallback. Install
  with the constraints file, and after adding a package regenerate
  `requirements/constraints.txt` with `pip freeze`, keeping its header. The
  error "An Application Control policy has blocked this file", on a wheel
  that has loaded before, is usually transient: retry. Only the user decides
  whether to turn off Smart App Control.

## Architecture

```
app/core/         settings, async engine, security, i18n (Message), translation catalog, exceptions
app/shared/       BaseRepository, response envelope, access control, activity-log service, custom fields, seo
app/modules/<m>/  models/ repositories/ schemas/ services/ routers/ permissions.py constants.py
app/api/v1/router.py   mounts each module's router
```

### Layers

- **Routers** parse input, call one service, and wrap the result with
  `success_response`, `created_response`, `paginated_response` or
  `deleted_response` from `app/shared/schemas/response.py`. The envelope is
  `{success, message, data, error_code, errors}`. Routers run no queries.
- **Services** hold the business rules, write the activity log and call
  `await self.session.commit()`. They raise `AppException` subclasses
  (`NotFoundException`, `ConflictException`, `ForbiddenException` and so on)
  that carry a `Message`.
- **Repositories** extend `BaseRepository` and only query and `flush()`.
  They never commit.
- **Models** subclass `Base`, which derives the plural table name.
  `alembic/env.py` imports every `app/modules/*/models` package, so a new
  module's tables are picked up by autogenerate without extra wiring.

### Every user-facing string comes from the `translations` table

- **Never hard-code text.** Pass `Message("module.key", **params)`; it is
  rendered when the response is written, in the request's language (`?lang=`,
  then `Accept-Language`, then `en`). The lookup is the table in that
  language, then the table in `en`, then `app/locales/<lang>.json`, then the
  key itself.
- **Adding a message.** Put the key in both `app/locales/en.json` and
  `bn.json`, with the same placeholders, and keep the key a string literal.
  The files are nested JSON: the key `a.b.c` is stored as
  `{"a": {"b": {"c": ...}}}`.
  `tests/unit/test_locales.py` reads the code with `ast` and fails when a literal
  key is missing, when a language lacks a key, or when a placeholder never
  gets a value. A key built at runtime escapes these checks.
- **Changing existing text.** At startup and in `python -m scripts.seed`,
  `sync_missing` inserts only the keys the table lacks; it never overwrites a
  row. Editing the JSON therefore changes fresh databases only. An existing
  database needs `PATCH /api/v1/translations/entries/{id}` or
  `POST /api/v1/translations/import`. When a message's meaning changes
  (`media.too_large` once said "image" and now covers every kind of file),
  give it a new key instead, `media.file_too_large`: a key the table lacks
  reaches every database at its next startup.
- **Records have label keys too.** The families are:
  - `labels.role.<slug_with_underscores>.name|description`, and the same
    for `labels.category.<slug>.*`, `labels.category_type.<slug>.*` and
    `labels.gallery.<slug>.*`;
  - `labels.media_file.<id_hex>.title|alt_text|caption`, keyed by id
    because a library file has no slug, and
    `labels.menu.<id_hex>.title|description` for the same reason;
  - `labels.list_item.<slug>.title|description`, and
    `labels.list_field.<id_hex>.name`, keyed by id since a field has no
    slug;
  - `labels.post.<slug>.title|excerpt|content`, plus the metadata's text:
    `meta_title|meta_description|meta_keywords|og_title|og_description`;
  - `labels.setting.<key>.label|description`, and `.value` for a
    translatable setting; a key never changes, so nothing moves;
  - `labels.notification.<id_hex>.title|short_message|details_content`,
    keyed by id since a notification has no slug, and
    `labels.announcement.<id_hex>.title|content|button_text` for the same
    reason;
  - `labels.permission.<code>.description`;
  - `labels.permission_action.*`, `labels.permission_resource.*` and
    `labels.permission_group.*`;
  - the `labels.permission_name` template: `{action} {resource}` in en,
    `{resource} {action}` in bn;
  - `labels.<enum>.<value>` for each enum shown to users (user status, data
    scope, activity action, module and status, device, and so on).

  A new enum value, permission resource or permission action needs its
  label keys, and the locale tests enforce this.
- **A record with translated labels** (roles, category types, categories,
  galleries, library files, menu items, list items and fields, posts,
  settings, notifications, announcements)
  writes them with `LabelWriter`:
  `write()` the request language's text on create and update,
  `move_prefix()` when the slug changes, `remove_prefix()` when the row is
  deleted for good, then `publish()` after the commit. The row's `name` and `description` columns
  hold the default language and change only when the edit is made in it.
  Its read schemas swap in the label in an `after` model validator. Keep
  the slug short enough that the longest key fits in 255 characters.
- **Stored messages must stay translatable.** Activity entries keep
  `description_key` and `description_params` next to an `en` rendering. A
  parameter that names a record with its own label must therefore be the
  label, not rendered text: `role_label(role)`, which is
  `Message.label(key, fallback)`, rather than `role_name(role)`. Rendered
  text is fine in exceptions, because they are rendered right away.

### Access control (`app/shared/access`, `app/modules/*/permissions.py`)

- **Every route declares its access.** It uses one of:
  - a dependency from its module's `permissions.py` (`can_view()` and so on,
    wrapping `require_permission`, `require_scoped` or
    `require_self_service` from `app/modules/auth/dependencies.py`);
  - `public()`;
  - `own_account()`.

  A route without one is logged at startup and fails
  `tests/unit/test_route_access.py`.
- **Website reads live under `/public/`** (`/public/categories`): their own
  routers, marked `public()`, GET only, and returning only what any visitor
  may see (active records of active types). The route-access tests allow
  `public()` there and refuse a write. `/public/announcements` alone reads
  an optional token (`OptionalUser`) to answer for the caller's roles; an
  invalid one is a 401, and nothing is narrowed, since no guard ran.
- **The public writes are `POST /contact-form` and the newsletter's
  `POST /newsletter/subscribe|confirm|unsubscribe`**: a visitor sending a
  contact form or managing a subscription, outside `/public/`. Instead of
  a permission, the two forms are rate limited per connection and the
  other two need a link's token. The route-access tests allow these four
  by name and refuse any other.
- **Permission codes are `resource.action`, and the `permissions` table
  follows the routes.** It is synced at every startup
  (`PermissionService.sync_system_permissions`):
  - **A new code.** Every code a route uses is created and granted to
    super-admin only, and so is a permission created through
    `POST /permissions`. Granting it to another existing role is the
    administrator's decision, or the job of a new data migration. The seed
    fills grants only for roles that hold none yet.
  - **A code no route uses any more.** Once the last endpoint guarded by it
    is removed, the permission is deleted with every role's grant and its
    labels. The activity log records which roles held it, at which scope.
    Only built-in permissions (`is_system`) are removed; ones made through
    `POST /permissions` are the administrators'.
  - **Keep `SYSTEM_PERMISSIONS` equal to the route codes.**
    `tests/unit/test_route_access.py` checks both directions, and
    `test_locales.py` refuses `labels.permission.*` keys for codes that are
    not declared. When you remove an endpoint, also remove its code and labels
    if no other route uses them.
  - **Caveat.** Starting an older build, or another branch, against the same
    database removes the permissions that only newer routes use, and admins'
    grants of them go too.
- **Grants carry a data scope:** `own`, `assigned` or `all`.
  `app/shared/access/registry.py` maps each scoped model to its resource and
  rule, and a session hook applies the filter automatically. A resource that
  is not in the registry can be granted only at `all`. Library files are
  scoped by uploader; support tickets by requester (`own`) and assignee
  (`assigned`). A default grant narrower than `all` goes in
  `NARROWED_DEFAULT_GRANTS`: content-editor's `media.delete` and the
  customer's `ticket.view|create|reply`, all at `own`. A code that must
  not be narrowed is pinned in `PERMISSION_SCOPES`, as `ticket.view_all`
  and `ticket.assign` are to `all`.
- **Rank policy (`app/modules/roles/policy.py`).** Each role has a level:
  super-admin 100, admin 90, support 60, content-editor 50, customer 10.
  Services call `ensure_can_manage`, `ensure_outranks`,
  `ensure_can_hand_out`, `ensure_can_grant` or `ensure_level_below` with the
  signed-in `actor`. Code that passes no actor (the seed, scripts,
  registration) is unrestricted.

### Activity log

Before committing, services call
`self.activity.record(ActivityAction.X, entity=..., description=Message(...), old_values=..., new_values=...)`.
They build the values with `snapshot()` and `diff()` from
`app/shared/services/activity_log_service.py`, which masks sensitive fields.
The log is append-only.

### Migrations

- **Revisions.** There are seventeen schema revisions and twelve data
  revisions. File names follow `YYYY_MM_DD_HHMM-<rev>_<slug>.py`.
  - **First data revision.** Seeds the system roles, the 21 system
    permissions of the time and the default grants. Startup has since
    removed one of them, `activity_log.export`, because no route uses it.
  - **Second.** Adds the `category.*` permissions and grants them to
    super-admin, admin and (all but `delete`) content-editor.
  - **Third.** Adds `media.*` and `gallery.*`. Admin gets all of them.
    Content-editor gets all but `gallery.delete`, with `media.delete` at
    `own`.
  - **Fourth.** Seeds the Menu Category type (pinned id, slug
    `menu-type`, en and bn labels) and `menu.*`. Admin gets all of them,
    content-editor all but `menu.delete`.
  - **Fifth.** Seeds the List Category type (pinned id, slug `list-type`,
    en and bn labels), `list.*` and `list_field.*`. Admin gets all of
    them; content-editor gets `list.view|create|update` and
    `list_field.view`, so it fills lists in but neither designs their
    forms nor deletes.
  - **Sixth.** Seeds the Post Category type (pinned id, slug
    `post-category`, en and bn labels), `post.*` (with the new `publish`
    action) and `post_comment.*`. Admin gets all of them; content-editor
    gets `post.view|create|update` and `post_comment.view|update`, so it
    writes posts and moderates comments but neither publishes nor deletes.
  - **Seventh.** Seeds 35 site settings with values (seven groups, each
    system and public, en and bn labels, bn values for the translatable
    ones) and `setting.*`. Super-admin and admin get all four;
    content-editor none, as in bwin.
  - **Eighth.** Seeds `inquiry.view|update|delete` (super-admin and admin
    all three, support `view` and `update`, content-editor `view`, as in
    bwin) and the contact form's two rate-limit settings, in the
    `contact_form` group, system and not public.
  - **Ninth.** Seeds `notification.view|create|update|delete`:
    super-admin and admin all four, support `view`, content-editor none,
    as in bwin less its unused `notification.send`.
  - **Tenth.** Seeds `subscription.view|create|update|delete`
    (super-admin, admin and content-editor all four, as bwin's content
    manager; support `view`) and the newsletter's four settings in the
    `newsletter` group, system and not public: the confirmation and
    unsubscribe pages (`url`) and the signup's rate limit.
  - **Eleventh.** Seeds the fourteen `ticket.*` codes (super-admin and
    admin all, support all but `ticket.delete`, customer
    `ticket.view|create|reply` at `own`), the four `support` settings
    (reopen window, attachment size, count and types; system, not public),
    and the Support Ticket category type (pinned id, slug
    `support-ticket`, en and bn labels) with five starting topics.
  - **Twelfth.** Seeds `announcement.view|create|update|delete`:
    super-admin, admin and content-editor all four (bwin's content
    manager), support `view` (bwin's editor).
  - **Category images.** The schema revision `e0f1a2b3c4d5` turns each
    category's image URL into a library row and links it by
    `image_media_id`. It refuses to run while any image is not a `/media/`
    URL, since an external link has no file to move.
- **One concern per revision.** After autogenerating, read the result and
  split it if it mixes concerns. Then run `alembic check`.
- **Data migrations copy their constants.** They never import from `app`, so
  they apply the same data after the code changes. To change system roles,
  permissions or default grants for existing databases, add a new data
  migration. Never edit an applied one.

### Custom fields, the media library and galleries

- **Custom fields** (`app/shared/custom_fields`) are typed extra values a
  record carries: `FieldType`, the limits, `CustomFieldInput` and
  `CustomFieldRead`, and `resolve_custom_fields()`, which checks a submitted
  set and turns it into rows of the owner's own model. A record saves its
  whole set at once, through a `delete-orphan` relationship. Categories and
  posts use it; a new record type adds its own `<owner>_custom_fields` table
  with the same columns.
- **Every uploaded file is a library row** (`media_files`, module
  `app/modules/media`). Records refer to a file by its id, never by a URL
  of their own: a category's `image_media_id`, a gallery's items and cover.
  The one exception is a support ticket's attachments (see Support
  tickets): the library is served publicly and readable by every
  `media.view` holder, which a customer's files must not be.
  - **Checks.** `FileUploadService` inspects an upload before storing it.
    The extension must be in `formats.FORMATS`, the first bytes must match
    it, and the size must be under the kind's limit (`MAX_IMAGE_SIZE_MB`,
    `MAX_DOCUMENT_SIZE_MB`, `MAX_VIDEO_SIZE_MB`). SVG and HTML are left out
    because they can carry script.
  - **Storage.** Files go under `library/YYYY/MM/<uuid>.<ext>` through the
    `StorageDep` backend. The local backend writes under `UPLOAD_DIR`, and
    the app serves it at `/media` with `nosniff`.
- **Uploading as part of another change.** A route that uploads a file for
  another record (`POST /categories/{id}/image`) calls
  `MediaService.add_upload()`, which does not commit. On failure it calls
  `discard_pending()`; after the commit, `publish()`. The route also needs
  `media.create`.
- **Choosing existing files.** A service resolves ids through
  `MediaPicker.pick()` or `pick_one(..., accept=...)`.
  - **The admin panel's popup** lists choices with `GET /media/picker`
    (`MediaService.list_pickable`). It learns from `GET /media/picker/options`
    (`picker_options()`) whether to offer an upload and the accepted
    extensions, types and size limits. A record type that takes a file
    adds nothing there. It accepts the chosen id, and may add a
    `PUT /<record>/{id}/<field>` taking `{media_id}`, as categories do.
  - **Access.** The picker checks `media.view` and its scope itself. Don't
    guard a route that picks files with `media.view`: the guard would
    narrow every library query of the request, including files that others'
    records already use.
  - **Refusals.** A missing, trashed or out-of-reach id gives
    `media.unknown`; a file of a kind not in `accept` gives
    `media.wrong_type`.
- **Usage.** `app/modules/media/usage.py` lists every place a live record
  can use a file. A module that starts storing media adds its query there.
  Trash and purge are refused while a file is in use. A restored record
  lets go of files trashed meanwhile.
- **Removing a file.** Only a permanent delete removes the bytes: after the
  commit, best effort. Deleted records that still point at the file let go
  through their foreign keys.

### Menus (`app/modules/menus`)

- **A navigation is a category** of the Menu Category type, which the
  data migration seeds under `MENU_CATEGORY_TYPE_ID` (the same id as in
  bwin). `MenuService` finds the type by that id, then by the slug
  `menu-type`, and every write checks that an item's category is of that
  type and active (`_resolve_menu_category`). A foreign key can only say
  "some category".
- **The tree** follows the category tree's rules: a parent in the same
  navigation, no cycles, `MAX_MENU_DEPTH` levels, `sort_order` from 0 with
  `reorder` and `move`. bwin's 1-based `order` was not carried over.
- **Categories know about menus.** `CategoryService` refuses to delete a
  category, or move it to another type, while live menu items are filed
  under it (`MenuRepository.count_in_category`).
- **The website** reads `/public/menus/{category_slug}`. An inactive item
  drops out with its whole branch (`visible_rows`); the admin tree shows
  everything.

### Lists (`app/modules/lists`)

Ported from bwin's master CRUD, which bwin's admin panel calls "List".

- **A list is a category** of the List Category type, seeded under
  `LIST_CATEGORY_TYPE_ID` (bwin's id for `list-type`). `ListTaxonomy`
  finds the type by id, then slug, and every write checks the category is
  of that type and active (`resolve`); reads and restores pass
  `active=False`. A sublist is a child category.
- **Three tables.** `list_fields` is each list's form (a key unique among
  the list's live fields, by partial index; stored options for choice
  types; `sort_order` from 0). `list_items` holds the entries (slug,
  translated title and description, link, video link, picture,
  `sort_order` from 0). `list_item_values` holds one answer per item and
  field, saved through a `delete-orphan` relationship; reload with
  `ListItemRepository.reload` after a save.
- **Answers are checked on every write** by `services/values.py`
  (`resolve_values`): only the list's own fields, once each, only active
  ones, every active required one, each through the shared
  `clean_value`. A blank answer is no row at all. A submission replaces
  the answers but keeps those to inactive fields; moving an item to
  another list needs that list's `values` when it holds answers.
- **Answered fields keep their shape.** Changing a field's type or list,
  or deleting it, is refused while any answer exists (deleted items'
  included: the foreign key is `RESTRICT`), and so is removing an option
  an answer picked (`count_answers_with`; a checkbox answer is a JSON
  array).
- **Permissions.** `list.*` guards items and the read-only `/lists`
  routes (overview and form); `list_field.*` guards the form designer.
- **Categories know about lists.** `CategoryService` refuses to delete a
  category, or move it to another type, while live list items or fields
  are filed under it.
- **Media.** An item's picture is `image_media_id`; an `image` field's
  answer is a library URL. `usage.py` lists both.
- **The website** reads `/public/lists/{category_slug}`: the list and its
  active sublists, each with active fields and items, answers as
  `{field_key: value}`, typed (`ListService.public_tree`).

### Posts (`app/modules/posts`)

Ported from bwin's blogs, without the blog/article `type`.

- **A post is filed under a category** of the Post Category type, seeded
  under `POST_CATEGORY_TYPE_ID`. `PostTaxonomy` finds the type by id, then
  slug, and every write checks the category is of that type and active
  (`resolve`); restores pass `active=False`.
- **Publication is bwin's workflow.** A post is created as a draft;
  `publish`, `unpublish` and `archive` have their own routes under
  `post.publish`, and `status` is not in the update. A published post with
  a future `published_at` is scheduled: `is_live` and the repository's
  `live()` compare the date with now, so no job flips it. Publishing
  without a date keeps the first one; a published post needs a new date.
- **Featured video**: `featured_video_url` (a YouTube link, reduced to its
  watch address by `video.youtube_id`) or `featured_video_media_id` (a
  library video), never both: 422 when both are sent, and an update that
  gives one clears the other.
- **SEO and social** (`app/shared/seo`, ported from bwin):
  `SEOFieldsMixin` adds the columns, `SEOInput` checks what an editor
  sends (robots directives, canonical URL), `SEOValues` is what is
  stored and `SEORead.resolve` fills every gap for a page. The text fields
  are translated like the post's own.
- **Custom fields, order, pictures** follow categories and lists:
  `post_custom_fields` through `resolve_custom_fields`, `sort_order` from 0
  per category with `reorder`, and `image_media_id` with the usual
  choose/upload/clear routes. `usage.py` lists the picture, the library
  video, the social image and `image` custom fields.
- **Comments and reactions** are written by any signed-in account through
  the `own_account()` routers `/my-post-comments` and `/my-post-reactions`,
  and only on a live post of a visible category (`PostService.live_post`).
  A comment is `pending` until approved, unless its author holds
  `post_comment.update`; an author's edit sends it back. Replies go one
  level deep. A reaction is one row per account and post, set by an
  upsert, and not written to the activity log.
- **Counts.** `PostService.attach_engagement` puts `reaction_counts` and
  `comment_count` on the loaded rows for the response schemas, in two
  grouped queries per page.
- **Categories know about posts.** `CategoryService` refuses to delete a
  category, or move it to another type, while live posts are filed under
  it.
- **The website** reads `/public/posts` (live posts of active categories;
  `category` includes subcategories; `order=latest|manual`),
  `/public/posts/{slug}` and `/public/posts/{slug}/comments`.

### Settings (`app/modules/settings`)

Ported from bwin's settings; the table is `settings`.

- **One value per row**, text in `value`, read by `value_type`
  (`SettingType`). `values.clean_value` checks and normalizes every write
  (booleans to `true`/`false`, decimals to two places, colors lower
  case); `typed_value` types it for the website. An `image` setting holds
  a library file in `media_file_id` (listed in `usage.py`); a `menu`
  setting holds a Menu Category category's slug, checked on write.
- **Flags.** `is_system` (seeded: cannot be deleted, only cleared),
  `is_secret` (text only; masked as `********` in every response, never
  public or translated, redacted in the activity log, and the mask is
  refused as a value), `is_public` (served by `/public/settings`),
  `is_translatable` (text types only; the value is a label per language,
  the column holds the default language, as for posts).
- **Groups** are free text; `SettingGroup` names the seeded ones, which
  sort first and have `labels.setting_group.*`. A group exists while a
  row carries it. `sort_order` from 0 within a group, with a reorder.
- **Saving a form** (`PATCH /settings`) checks every value before writing
  any and logs one entry naming the changed settings; an unchanged value
  writes nothing.
- **The API reads few settings**: the website reads the rest. The contact
  form's rate limit reads two through `SettingService.integer`, which falls
  back to a default when one is missing or no longer a number; the
  newsletter reads its rate limit the same way and its two pages through
  `SettingService.text` (blank is the default); the support desk reads its
  four (`SupportSettingKey`) the same ways. bwin's
  integration groups (SMTP, social sign-in, payments, Zoom, Google
  Translate) were left out because webify has none of those features;
  `.env` still configures auth (`FRONTEND_URL`, device limits).

### Contact inquiries (`app/modules/inquiries`)

Ported from bwin's inquiries; the table is `contact_inquiries`.

- **Every form writes one table.** `type` names the form by its page's URL
  segment (`contact-us` by default; a path or URL is reduced to it);
  `interested_in` is an array of `InterestedIn` options, which are this
  platform's own (bwin's named its services) and named under
  `labels.inquiry_interest.*`. The visitor's words are not translated.
- **The public form** (`POST /contact-form`) replies with one fixed
  sentence whether it stored the inquiry or took it as a repeat of the
  same form from the same address within five minutes, so it reveals
  nothing about stored addresses. It is rate limited per
  `X-Forwarded-For` address, counted in the table (deleted rows
  included), by the `contact_inquiry_rate_limit_*` settings; 0 turns the
  limit off. A request without an address is let through.
- **The inbox** (`/contact-inquiries`). Opening one marks it read with
  `read_at` and `read_by`, once; every opening is logged as a `view`.
  A status change keeps the note unless `notes` is sent, and null clears
  it. A write that changes nothing writes and logs nothing. Deletes are
  soft; the logged snapshot leaves out the message and user agent.
- **Left out of bwin's:** the email to the site's inbox and the
  acknowledgement to the visitor (webify sends no email yet), and the
  never-used `inquiry.export` code.

### Notifications (`app/modules/notifications`)

Ported from bwin's notifications; the tables are `notifications` and
`notification_recipients`.

- **Sending resolves the audience in the same transaction.**
  `NotificationRecipientService.resolve` inserts one recipient row per
  active account (`global`), per active holder of the roles in
  `target_ids` (`role`), or per account in `target_ids` (`user`), with
  set-based `INSERT ... SELECT ... ON CONFLICT DO NOTHING`, and stores the
  count in `total_recipients`. It never commits; the service that owns
  the operation does. Unknown targets are refused by id first.
- **Text** is written in the request language as labels; the columns hold
  the default language. The picture is `image_media_id` (listed in
  `usage.py`), bwin's `image_url` before.
- **Published means frozen**: wording, picture, details page and
  `publish_at`, and the audience. `is_active`, `expires_at` and
  `priority` still change, and wording may be added in a language that
  has none of its own yet (`_has_own_wording`; in the default language
  the columns count, unless the text was first written in another). A
  field resent as it reads is no change, and an update that changes
  nothing writes and logs nothing. Before publication a new audience is
  rebuilt from scratch, discarding reads.
- **Counters.** `total_reads` moves once per recipient (the read
  percentage's numerator), `total_detail_views` on every visit, both by
  SQL `UPDATE` (`adjust_counters`); `statistics` counts from the rows.
- **Your own** (`/my-notifications`, `own_account()`): every lookup goes
  through the caller's own recipient row, and one sent to someone else is
  a 404, not a 403. A withdrawn, switched-off or scheduled notification is
  not found; an expired one still opens (bwin's did not), though the list
  shows it only with `include_expired`.
- **`NotificationManager`** is how other modules raise one:
  `send_event(SystemEvent.X, user_ids=|role_ids=, params=)` renders
  `notifications.events.<event>.title|short_message` into every language.
  It never commits and never raises (its writes run in a savepoint); the
  caller commits, then calls `manager.publish()` for the labels. Nothing
  calls it yet.

### Newsletter (`app/modules/subscriptions`)

Ported from bwin's subscriptions; the table is `subscriptions`.

- **Confirmed opt-in.** A website signup is `pending` until its link is
  followed (`confirm`); only the token's SHA-256 is stored, spent once,
  seven days at most. The unsubscribe token is an HMAC of the row's id
  under `SECRET_KEY` (`tokens.py`): derived, so any send can put it in a
  footer, never stored, never expiring; rotating the secret voids them.
- **The signup reveals nothing.** `subscribe` returns nothing in every
  case and the route one fixed sentence: an address on the list is sent
  nothing, a repeat within `SUBSCRIPTION_CONFIRMATION_COOLDOWN` is sent
  nothing, and anything else (pending, unsubscribed, bounced, deleted)
  goes back to `pending` with a fresh link. Each case leaves an activity
  entry, and the rate limit (`newsletter_rate_limit_*` settings) counts
  those entries per `X-Forwarded-For` address (`SIGNUP_ACTIVITY_KEYS`),
  not rows: counting rows would let a caller tell a subscribed address
  from the rest. A new address is inserted with `ON CONFLICT DO NOTHING`,
  so two simultaneous signups make one row.
- **The address is unique across deleted rows**, as in bwin: a deleted
  row still holds it, a signup revives it, an admin `POST` is refused
  with `subscriptions.email_in_trash`, and its unsubscribe link still
  works.
- **Status moves only through transitions** (`confirm`, `unsubscribe`,
  and by hand `/subscribe`, `/unsubscribe`, `/bounced`), each logged; a
  move to where it already is is `409`. `PATCH` corrects the address,
  name, source and language and writes nothing that changes nothing.
  `is_mailable` (live and in `MAILABLE_STATUSES`) is who a send reaches.
- **`language`** is the language to write to the address in, the
  request's at signup; bwin had no such column.
- **Delivery.** Webify sends no mail: `delivery.py` logs the
  confirmation link outside production, behind `ConfirmationLinkSender`,
  as password recovery does. Nothing sends to the list yet;
  `SubscriptionService.unsubscribe_link` is what a send would use.

### Support tickets (`app/modules/support`)

Ported from bwin's support tickets, with its student as the **requester**
(`requester_id`), its trainer as an **agent** and its course left out. Seven
tables: `support_tickets` and its `messages`, `attachments`, `activities`,
`assignments`, `status_history` and `feedback`.

- **Who may do what** is split three ways. The route checks the code; the
  data scope (`SupportTicketScope`: `own` is the requester, `assigned` the
  assignee) narrows every query; `policy.py` answers, as pure functions,
  what neither can: whether *this* ticket is the caller's to close,
  reopen, rate, edit or remove a file from. `scope_for` gives the widest
  reach (`ticket.view_all` or `ticket.assign` open the whole queue), and
  `is_staff` is anyone reaching past their own tickets. A ticket out of
  reach is `NotFoundException("support_ticket")`, never a 403.
- **One write, four records.** A workflow move writes the status history,
  a timeline line, a system line in the thread and the activity log
  together (`_record_status_move`, `_record_handover`); `TicketTimeline`
  writes the module's own tables and never commits. A timeline line or
  system line stores its `Message` key and params next to the English, and
  the read schemas render it again in the reader's language.
  `clock_timestamp()` stamps these append-only rows, so their order holds
  within one transaction.
- **The lifecycle** is `STATUS_TRANSITIONS` (`can_transition`): never back
  to `open`, `closed` left only by `reopen`, which keeps to the
  `support_ticket_reopen_days` window from `closed_at` (0 never, negative
  without a limit) and refuses a merged ticket. `status_after_reply` turns
  the ticket round on a reply; an escalated ticket is moved only on
  purpose. Unlike bwin, a requester's reply to an untouched ticket leaves
  it `open`, and a ticket is assigned only to an active account that is
  staff (`_require_agent`).
- **Internal notes** need `ticket.internal_note` to write and to read; the
  thread and the timeline are filtered by the same decision
  (`get_detail`), so the trace of a note does not leak either.
- **Numbers** are `TKT-<year>-<6 digits>` from `next_ticket_no`, under a
  transaction-level advisory lock per year and `@unscoped_lookup`, so a
  customer's narrowed session still counts every ticket.
- **Attachments are not library files.** They are stored through
  `LocalStorageBackend` under `PRIVATE_UPLOAD_DIR`
  (`support_tickets/<ticket hex>/<uuid>.<ext>`), checked by
  `FileUploadService` (the extension must be in the settings' list and in
  `formats.FORMATS`, the bytes must match) and served only by the
  download route, with `nosniff`. Bytes are written before the row and
  deleted again if the transaction fails; a removed attachment keeps its
  row (soft delete) and loses its bytes after the commit.
- **Merging** moves the duplicate's replies and files to the target, moves
  the counters, closes the duplicate and points it there
  (`merged_into_id`).
- **The CSV export** goes through `list_tickets`, so it holds only what
  the caller may open, renders headings and labels in the reader's
  language, and makes cells that would start a spreadsheet formula inert
  (`safe_cell`).
- **Categories know about tickets.** A ticket's topic is a category of the
  Support Ticket type (`SupportTaxonomy`, by pinned id then slug), and
  `CategoryService` refuses to delete a category, or move it to another
  type, while live tickets are filed under it.

### Announcements (`app/modules/announcements`)

Ported from bwin's announcements; the tables are `announcements` and
`announcement_roles`.

- **One active per placement and audience.** A constraint cannot say
  that across two tables, so `_replace_active` does: whenever an
  announcement is or stays active after a write, it takes a
  transaction-level advisory lock on its placement and switches off,
  whole, every other active one there sharing guests or any role, each
  logged as `activity.announcements.replaced`. A delete switches it off,
  so a restore cannot put a second one in front of an audience.
- **The state is checked as it would be after the write**
  (`check_announcement`): an audience, both halves of a button, and once
  active what it shows (content, or `image_media_id`). Every problem
  comes back at once in `errors`, each against its field.
- **Text** (title, content, button text) is written in the request
  language as labels. The columns hold the default language, or the
  first language written when they are empty. Emptying a field empties
  it in every language (`remove_prefix` on that key), since no content
  or no button is the announcement's shape, not its wording.
- **The image** is `image_media_id` (bwin's `image` path), with the
  usual upload/choose/clear routes; `usage.py` lists it. Clearing it is
  refused while an active `image` announcement shows it.
- **The website** (`current_for`): a guest gets `for_guests` ones, a
  signed-in account those addressed to a role it holds and never the
  guest ones; its highest role wins a placement, then the latest
  activation. A deleted role reaches nobody (`Announcement.roles`).
- **Choosing roles needs `role.view`**, which content-editor lacks: it
  writes announcements for guests, or for roles an admin set.

## psycopg and SQLAlchemy quirks

- **Insert counts.** Async `rowcount` is -1 for INSERT, including
  `ON CONFLICT DO NOTHING`. Count written rows with
  `BaseRepository._count_written(statement, Model.id)`, which uses RETURNING.
- **Test pooling.** The engine uses `NullPool` when `ENVIRONMENT=testing`.
- **Reload after an orphan delete.** `refresh()` passes its expiry on to the
  children (`refresh-expire`, part of `cascade="all"`). After a flush that
  deleted an orphan, it does not load the children's own relationships
  again, so rendering them is lazy IO and raises `MissingGreenlet`. Load the
  parent again with `populate_existing`, as `GalleryRepository.reload` does.

## Tests

There are two layers, one folder each. `tests/conftest.py` marks every test
with its layer (`-m unit`, `-m integration`), runs unit tests first, and
refuses a test file outside both folders.

- **Unit tests (`tests/unit`)** need no database and no server.
  `tests/unit/conftest.py` blocks every psycopg connection, so a test that
  reaches the database fails with a message saying so. Use them for rules
  that live in a function or class: rank policy, validation, i18n, activity
  snapshots, permission constants, the route-access audit, locale files and
  migration scripts.
  - `factories.py` builds unsaved `User`, `Role` and `Permission` objects,
    with relationships set in memory.
  - `helpers.raises_message` asserts an exception's message key.
  - The `translations` fixture sets catalog entries for one test.
  - `factories.make_media` builds a library file, and `media_samples.py`
    builds file headers (PNG, GIF, WebP, JPEG) for upload tests.
  - Services are tested with fake repositories (`AsyncMock`), as in
    `test_role_service.py`.
- **Integration tests (`tests/integration`)** call the real API through
  `TestClient` against `webifydb_test`. Uploads go to a temporary
  `UPLOAD_DIR`, and ticket attachments to a temporary
  `PRIVATE_UPLOAD_DIR`, which `tests/conftest.py` removes when the run
  ends.
  - `support.py` holds the demo-account constants (`SUPER_ADMIN`, `ADMIN`,
    `SUPPORT`, `EDITOR`, `CUSTOMER`, `SUSPENDED`), `PASSWORD`,
    `unique_email()`, `sign_in` and `bearer`.
  - `conftest.py` provides `client`, `auth_headers` and `session`. One client
    and one event loop serve the whole session.
  - If Postgres is unreachable, the run stops with exit code 10 and a message.
- **Every endpoint needs a passing test.** `test_endpoint_coverage.py` runs
  last. On a full integration run it fails for every OpenAPI operation that
  no test got a successful (below 400) response from. It is skipped when
  only some tests run or another test failed. A route that really cannot be
  called in tests goes in its `EXEMPT` dict with the reason.
- **What a new feature needs:**
  - unit tests for its rules;
  - for each endpoint, integration tests for the success path, a 403 for a
    role without the permission, a validation error, and a `?lang=bn`
    response.
- **Coverage.** `pytest --cov` measures `app/` with branches and fails under
  `fail_under` in `pyproject.toml`, which was 94% when 94.6% was measured.
  Raise it as coverage grows; never lower it to get a change through.
- **Clean up what a test creates.** The database persists between runs, so
  name test data for cleanup and remove it in fixtures:
  - roles start with `qa-role-` or `qa-grants-`;
  - permission codes start with `qa_`;
  - translation keys go in the `qa.` namespace;
  - category types start with `qa-type-`, categories with `qa-cat-` and
    galleries with `qa-gal-`. A test navigation or list is a `qa-cat-`
    category of the Menu or List Category type, and a test post or support
    category one of the Post or Support Ticket Category type;
    `remove_test_categories()` removes the menu items, list items (with
    their answers), list fields, posts (with their comments and reactions)
    and support tickets filed under one, and their labels, before the
    categories;
  - uploaded files are named with `qa_file()`, so their names start with
    `qa-`. `remove_test_media()` and `remove_test_galleries()` in
    `support.py` delete the rows and labels; the bytes go to a temporary
    `UPLOAD_DIR`;
  - settings' keys start with `qa_`; `remove_test_settings()` deletes
    them with their labels. Tests read the seeded settings but never
    change their values;
  - contact inquiries come from `unique_email()` addresses, which
    `remove_test_inquiries()` deletes, and each test sends from an
    `X-Forwarded-For` address of its own, so the rate limit counts its
    submissions alone;
  - newsletter subscriptions use `unique_email()` addresses, which
    `remove_test_subscriptions()` deletes; each signup comes from an
    `X-Forwarded-For` address of its own, and the tests catch the
    confirmation links by swapping the service module's `default_sender`;
  - support tickets' subjects start with `qa-`;
    `remove_test_support_tickets()` deletes them, deleted and merged ones
    included, and everything that hangs off them goes through the foreign
    keys. A test that needs another customer uses a fresh `unique_email()`
    account; one that needs a ticket closed long ago moves that ticket's
    `closed_at`, never the reopen setting;
  - announcements' titles start with `qa-`; `remove_test_announcements()`
    deletes them with their labels (audience rows cascade). The tests
    look role ids up as admin;
  - notifications' titles start with `qa-`; `remove_test_notifications()`
    deletes them with their labels (recipient rows cascade). A test that
    counts what an account received uses a fresh `unique_email()`
    account, since other tests notify the demo accounts;
  - accounts use `unique_email()`.

  Don't change the seeded demo accounts. Password reset is throttled per
  account, so reset tests use a fresh account.

## Claude Code setup

- **Shared settings.** `.claude/settings.json` allows the commands above
  and denies reading `.env`. Its hooks start Python through
  `scripts/venv-python.sh`, which finds the venv on Windows and elsewhere.
- **After every Edit or Write**, `.claude/hooks/format_python.py` applies
  `ruff --fix` and `black` to the edited `.py` file and reports lint it could
  not fix.
- **When Claude stops**, `.claude/hooks/test_gate.py` runs the tests.
  - **When it runs.** Only if Claude touched this project during the turn
    and the files the tests depend on (`app`, `tests`, `alembic`, `scripts`,
    `requirements`, the config files) changed since the last run.
  - **What it runs.** The whole suite: unit tests first, then integration.
  - **On failure** it blocks Claude from stopping and hands over the
    output, at most three times per turn.
  - **When it only warns.** If Postgres is down or the run times out.
  - **State.** The last result is kept in `.claude/state/` (gitignored), so
    an unchanged tree is not tested twice.
  - **Turning it off.** Set `WEBIFY_TEST_GATE=off` under `env` in
    `.claude/settings.local.json`.
- **Sessions in the parent folder.** Claude Code reads `.claude/settings.json`
  only from the folder a session starts in. Sessions usually start in the
  parent folder `api_admin_web_prototype`. Its `.claude/settings.json`, which
  is outside this repository, runs the same hooks for anything under
  `webify_apis/`. Change both files when changing a hook.
- **Git hooks** (pre-commit; run `.venv\Scripts\python -m pre_commit install`
  once per clone).
  - A commit runs the file-hygiene checks, ruff, black and the unit tests.
  - A push runs the whole suite with coverage.
  - Every hook is a `local` hook that runs from the venv with `python -m`:
    Smart App Control blocks the `.exe` launchers that pre-commit installs
    for remote hook repositories.
- **Skill.** `.claude/skills/new-module` is the checklist for adding a
  feature module.
- **Personal files.** Put personal notes in `CLAUDE.local.md` and personal
  overrides in `.claude/settings.local.json`. Both are gitignored.

## Scope and history

- **Multi-tenancy is deferred.** The design document's plan (`tenant_id`,
  platform users separate from tenant users) is not built yet; every table is
  platform-level.
- **Commits.** Make one module or task per commit, as a conventional commit
  scoped to the module, for example `feat(roles): ...`, `fix(i18n): ...`,
  `test: ...` or `docs: ...`. Commit only when asked, and push only when
  asked. `main` tracks `origin`, a GitHub repository.
