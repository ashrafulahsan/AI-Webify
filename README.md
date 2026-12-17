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
- **Categories** - category types (taxonomies) holding trees of categories up
  to five levels deep, each with an image and its own typed custom fields,
  plus public read endpoints for the website.
- **Media library** - images, documents and videos uploaded once and used
  anywhere: a category's image, a gallery's files. Titles and alternative
  text in either language, a trash, and a record of where each file is used.
- **Galleries** - named, ordered selections of library files, with a cover,
  shown on the website.
- **Menus** - the website's navigations (main bar, footer, sidebar), each a
  tree of links up to five levels deep, with titles in either language and
  an optional picture from the library.
- **Lists** - content kept as a list (an FAQ, a team, testimonials), each
  with its own form of custom fields and ordered items that answer it, with
  titles in either language and an optional picture from the library.
- **Posts** - writing filed under categories, drafted and then published or
  scheduled, with text in either language, a picture and a featured video
  (YouTube or the library), custom fields, search and social metadata, an
  editors' order, and readers' moderated comments and reactions.
- **Site settings** - the website's name, logo, contact details, social
  links, header, footer, search and appearance settings, seeded with
  working values: typed and checked, text in either language, secrets
  masked, and read by the website in one request.
- **Contact forms** - what visitors send through the website's contact
  forms, kept in one inbox: read and unread, a status and an internal note
  for each, counts by status, option and form, and a rate limit per
  address.
- **Notifications** - announcements to everyone, to the holders of some
  roles or to chosen accounts, in either language, scheduled or at once,
  with a picture from the library; how far each reached; and every
  account's own list, badge, reads and archive.
- **Newsletter** - the website's signup with confirmed opt-in, a one-click
  unsubscribe link, and the list for staff: search and filters, counts,
  addresses added, confirmed, unsubscribed or retired by hand, and a rate
  limit per connection.
- **Support tickets** - customers raise tickets under the desk's topics
  and talk them through with the support team: replies, files, internal
  notes the customer never sees, assignment, priority, escalation, a
  status lifecycle with a reopen window, merging duplicates, a rating once
  it is done, and the desk's reports and CSV export.
- **Announcements** - the website's popup, header bar and footer bar, in
  either language, as text or a library image with an optional button,
  shown to guests and to chosen roles: one active per placement for each
  audience, switched on and off by hand.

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
  default-language text. Category types, categories and galleries work the
  same way, under `labels.category_type.<slug>.*`, `labels.category.<slug>.*`
  and `labels.gallery.<slug>.*`. A library file's title, alternative text and
  caption are under `labels.media_file.<id>.*`, a menu item's title and
  description under `labels.menu.<id>.*`, a list item's under
  `labels.list_item.<slug>.*`, a list field's name under
  `labels.list_field.<id>.name`, and a post's title, excerpt, content and
  metadata text under `labels.post.<slug>.*`. A setting's label and
  description, and the value of a translatable one, are under
  `labels.setting.<key>.*`.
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
  shared/        base repository, response envelope, data-scope enforcement,
                 custom fields, search and social metadata (seo/)
  modules/       one package per feature:
    auth/          sign-in, sessions, devices, password reset
    users/         accounts, identities, roles held, profile details
    roles/         roles and the rank policy
    permissions/   permission codes and role grants
    translations/  the translations table and its API
    activity_logs/ the audit trail
    categories/    category types, the category tree, custom fields, images
    media/         the media library: uploads, file checks, storage, usage
    galleries/     galleries of library files
    menus/         the website's navigations and their items
    lists/         lists: their fields (forms) and their items' answers
    posts/         posts, their comments and reactions
    settings/      site settings and what the website reads of them
    inquiries/     the contact forms' submissions and the inbox
    notifications/ announcements, their recipients, and each account's own
    subscriptions/ the newsletter: signup, confirmation, unsubscribe, the list
    support/       support tickets: the thread, files, workflow and reports
    announcements/ the website's popup, header and footer announcements
  api/v1/        the router every module mounts on
  locales/       en.json, bn.json - seed text for the translations table
alembic/         migrations: seventeen schema revisions, twelve data revisions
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

| Table                           | Holds                                                               |
| ------------------------------- | ------------------------------------------------------------------- |
| `users`                         | accounts; soft-deleted                                              |
| `user_identities`               | Google/Facebook sign-ins linked to an account                       |
| `user_details`                  | optional profile: address, work, education, links                   |
| `user_roles`                    | roles each account holds                                            |
| `user_devices`                  | devices an account signed in on                                     |
| `roles`                         | roles, with a level 0-100; soft-deleted                             |
| `permissions`                   | `resource.action` codes                                             |
| `role_permissions`              | grants, each at a data scope                                        |
| `refresh_tokens`                | hashed refresh tokens and why each was revoked                      |
| `password_reset_tokens`         | hashed reset links and one-time codes                               |
| `translations`                  | every message and label, per key and language                       |
| `activity_logs`                 | the audit trail                                                     |
| `category_types`                | taxonomies, such as "Blog Topics"; soft-deleted                     |
| `categories`                    | the tree in each type: parent, order, image; soft-deleted           |
| `category_custom_fields`        | each category's own typed fields and their values                   |
| `media_files`                   | the media library: one row per stored file; soft-deleted            |
| `galleries`                     | named, ordered selections of library files; soft-deleted            |
| `gallery_items`                 | each gallery's files, in order                                      |
| `menus`                         | navigation items: menu, parent, order, link; soft-deleted           |
| `list_fields`                   | each list's form: typed fields, options; soft-deleted               |
| `list_items`                    | each list's entries: title, link, picture; soft-deleted             |
| `list_item_values`              | each item's answer to each field of its list                        |
| `posts`                         | posts: text, picture, video, order, status; soft-deleted            |
| `post_custom_fields`            | each post's own typed fields and their values                       |
| `post_comments`                 | readers' comments and replies, moderated; soft-deleted              |
| `post_reactions`                | one reaction per account and post                                   |
| `settings`                      | site settings: typed value or library image, group, order           |
| `contact_inquiries`             | contact form submissions and their handling; soft-deleted           |
| `notifications`                 | announcements: text, audience, schedule, totals; soft-deleted       |
| `notification_recipients`       | one per account reached: read, viewed, archived                     |
| `subscriptions`                 | newsletter addresses: status, consent, language; soft-deleted       |
| `support_tickets`               | tickets: text, topic, people, status, priority, dates; soft-deleted |
| `support_ticket_messages`       | each ticket's thread: replies, internal notes, system lines         |
| `support_ticket_attachments`    | files attached to a ticket or a reply; soft-deleted                 |
| `support_ticket_activities`     | each ticket's timeline, in either language                          |
| `support_ticket_assignments`    | every handover, with its reason                                     |
| `support_ticket_status_history` | every status move, with its remarks                                 |
| `support_ticket_feedback`       | the requester's one rating of a finished ticket                     |
| `announcements`                 | popup, header and footer bars: text or image, button; soft-deleted  |
| `announcement_roles`            | the roles each announcement is shown to                             |
| `alembic_version`               | the applied migration                                               |

## Categories, media, galleries, menus, lists, posts, settings and contact forms

- **Categories** are grouped by category type and nest up to five levels.
  `GET /api/v1/categories/tree?category_type_id=...` returns a whole tree.
  A category's parent must be of the same type, a move takes the whole
  branch with it, and a type or category is deleted only once nothing is
  filed under it.
- **Custom fields** are typed extra values each category carries: text,
  textarea, number, date, datetime, boolean, email, url, radio, checkbox,
  select and image. Values are checked and normalized against their type
  (`"YES"` is stored as `"true"`), and the website gets them typed, as
  `{field_key: value}`.
- **The media library** (`/api/v1/media`) holds every uploaded file.
  - **Accepted files:** JPEG, PNG, WebP and GIF images; PDF, Word, Excel,
    PowerPoint, text and CSV documents; MP4, QuickTime and WebM videos.
    The contents must match the extension. SVG and HTML are refused because
    they can carry script.
  - **Size limits:** each kind has its own, `MAX_IMAGE_SIZE_MB`,
    `MAX_DOCUMENT_SIZE_MB` and `MAX_VIDEO_SIZE_MB`.
  - **Storage:** files are written under `UPLOAD_DIR` (default
    `app/storage/uploads`, not in git) and served at `/media/...`.
  - **Uploads:** `POST /media` takes one file, with an optional title,
    alternative text and caption. `POST /media/batch` takes up to 20,
    all or none.
  - **Removing a file:** `DELETE /media/{id}` moves it to the trash and is
    refused while a live category, gallery, menu item or list item uses
    it. See `GET /media/{id}/usage`. `DELETE /media/{id}/permanent`
    removes a trashed file for good.
- **The picker popup.** Where a record takes a library file, the admin
  panel opens a popup to choose an existing file or upload a new one. It
  shows the popup when `/auth/me` lists `media.view`.
  - `GET /media/picker?accept=image` lists the files the user may choose.
    Repeat `accept` for several kinds.
  - `GET /media/picker/options?accept=image` tells the popup whether to
    offer an upload (`can_upload`) and what a file must be: extensions,
    types, size limit, and a ready `input_accept` value.
  - A new file goes up through `POST /media`; its `id` is then used like a
    chosen one.
- **Choosing a category's image.**
  - On an existing category: `PUT /api/v1/categories/{id}/image` with
    `{"media_id": ...}` chooses a library image, and `POST` the same path
    with a file uploads one into the library.
  - In the create and edit forms, send `image_media_id`.
  - Choosing takes `media.view`; held at `own`, it reaches only the
    caller's own uploads. Uploading takes `media.create` too.
- **Galleries** (`/api/v1/galleries`) are built from library files of any
  kind, in order. `PUT /galleries/{id}/items` sets the whole list and
  `POST` adds to it. The cover is a chosen image, or else the gallery's
  first image.
- **Menus** (`/api/v1/menus`) hold the website's navigations.
  - **A navigation is a category** of the **Menu Category** type, which a
    migration seeds with a fixed id (slug `menu-type`). Create one through
    `POST /categories` with that type, such as "Main menu" or "Footer".
    `GET /menus/categories` lists them, for anyone with `menu.view`.
  - **Items** nest up to five levels, within one navigation. Each has a
    title and description (translated), an icon name, a link and an
    optional picture. A link must be `http(s)://`, a path (`/about`), an
    anchor (`#contact`), `mailto:` or `tel:`; `javascript:` and other
    schemes are refused.
  - **The tree.** `GET /menus/tree?menu_category_id=...` returns a whole
    navigation. `POST /menus/{id}/reorder` sets the order of an item and
    its siblings, and `PUT /menus/{id}/parent` moves a branch.
  - **What is refused.** Deleting an item that has children, and deleting
    a navigation, or moving it to another type, while live items are
    filed under it. A restore waits for the navigation and the parent.
  - **Pictures** work as for categories: `PUT /menus/{id}/image` chooses
    a library image, `POST` uploads one, `DELETE` removes it.
- **Lists** hold content kept as a list, ported from bwin's master CRUD.
  - **A list is a category** of the **List Category** type, which a
    migration seeds with a fixed id (slug `list-type`). Create one through
    `POST /categories` with that type, such as "FAQ" or "Team"; a sublist
    is a child category. `GET /api/v1/lists` lists them with how many
    fields and items each holds, for anyone with `list.view`.
  - **Fields** (`/api/v1/list-fields`, `list_field.*`) are a list's form:
    the same types as category custom fields, a key unique within the
    list, required or not, the options of a radio, select or checkbox, and
    an order. `GET /lists/{id}/form` gives the active ones with
    `list.view`, which is all a content editor needs to fill a list in.
  - **Items** (`/api/v1/list-items`, `list.*`) each have a title and
    description (translated), a link, a video link, an optional picture and
    their `values`: answers to the list's fields, by `field_id` or
    `field_key`. Every active required field must be answered, and each
    answer is checked against its field's type. Sending `values` replaces
    the answers; those to fields set inactive meanwhile are kept.
  - **Order.** Fields and items count `sort_order` from 0 within their
    list; `POST /list-fields/{id}/reorder` and `POST /list-items/{id}/reorder`
    take every id of the list in the new order.
  - **What is refused.** Changing a field's type or list, or deleting it,
    once any item (deleted ones included) has answered it; removing an
    option an answer picked; moving an item to another list without that
    list's answers; deleting a list, or moving it to another type, while
    live fields or items are filed under it.
  - **Pictures** work as for categories: `PUT /list-items/{id}/image`
    chooses a library image, `POST` uploads one, `DELETE` removes it. An
    `image` field's answer is a library URL, and also counts as a use.
- **Posts** (`/api/v1/posts`, `post.*`) are bwin's blog posts, without the
  blog/article split.
  - **A post is filed under a category** of the **Post Category** type,
    which a migration seeds with a fixed id (slug `post-category`). Make
    categories such as "News" through `POST /categories` with that type;
    `GET /posts/categories` lists the active ones for the post form.
  - **Publishing.** A post is created as a draft. `POST /posts/{id}/publish`
    takes it live, or schedules it with a future `published_at`;
    `unpublish` takes it back to draft and `archive` retires it. These need
    `post.publish`, which content editors lack: they write, an admin
    decides what goes live. The website shows a post once it is published
    and its date has passed, with nothing to run in between.
  - **Text** (title, excerpt, content and the metadata's text) is stored
    in the request language; the reading time is estimated from the
    default language's content.
  - **Featured video**: a YouTube link (`featured_video_url`, any watch,
    `youtu.be`, embed, Shorts or live link, stored as its watch address) or
    a library video (`featured_video_media_id`), not both. Responses carry
    `featured_video` ready to embed, through the privacy-enhanced player.
  - **SEO and social** (`seo`): meta title, description and keywords,
    canonical URL, robots directives, Open Graph title, description and a
    library image. Admin reads return what is stored (`seo`) and what the
    website renders (`seo_resolved`), every gap filled from the post.
  - **Custom fields** as for categories: in the create and update payloads,
    or `GET` and `PUT /posts/{id}/custom-fields`.
  - **Order**: `sort_order` from 0 within each category, and
    `POST /posts/{id}/reorder`; the website lists by it with
    `order=manual`.
  - **Pictures** work as for categories: `PUT /posts/{id}/image` chooses a
    library image, `POST` uploads one, `DELETE` removes it.
  - **Comments.** Any signed-in account comments on a live post that
    allows them, and edits or deletes its own, through
    `/api/v1/my-post-comments`. Replies go one level deep. A comment waits
    for approval unless its author holds `post_comment.update`; an edit
    sends it back. Moderators work through `/api/v1/post-comments`
    (`post_comment.*`), where `?status=pending` is the queue.
  - **Reactions** (like, love, haha, wow, sad, angry): one per account and
    post, through `PUT` and `DELETE /api/v1/my-post-reactions/{post_id}`.
    Posts carry their counts; `GET /posts/{id}/reactions` lists who
    reacted.
  - **What is refused.** Filing a post under a category of another type or
    an inactive one; deleting a category, or moving it to another type,
    while live posts are filed under it.
- **Site settings** (`/api/v1/settings`, `setting.*`) are bwin's settings,
  in a table named `settings`.
  - **Seeded.** A migration adds 35 settings with working values in seven
    groups: general (name, tagline, description, address, logo, favicon,
    time zone, posts per page, maintenance mode and message), contact,
    social links, header (navigation, button, sticky), footer (about
    text, navigation, copyright), search & analytics, and appearance
    (colors). They are public, and cannot be deleted, only cleared.
  - **Types** check every value: text, long text, HTML, on/off, whole and
    decimal numbers, JSON, link, email, color, image (a library file's
    id; `POST /settings/{key}/image` uploads one) and navigation (a Menu
    Category category's slug).
  - **Saving.** `PUT /settings/{key}` changes one value; `PATCH /settings`
    saves a form, all or nothing. A translatable value is written in the
    request language.
  - **Your own settings.** `POST /settings` adds one to any group, new
    ones included; `DELETE /settings/{key}` removes it. A secret is a
    text setting whose value always comes back as `********`, and is
    never public, translated or written to the activity log.
  - **Order and visibility.** `PUT /settings/groups/{group}/order` and
    `PUT /settings/{key}/visibility`. Admins hold every `setting.*` code;
    content editors none.
- **Contact forms** (`/api/v1/contact-inquiries`, `inquiry.*`) are bwin's
  contact inquiries, in a table named `contact_inquiries`.
  - **Sending.** `POST /api/v1/contact-form` is open to anyone: name,
    email, phone, one or more options in `interested_in` (work or hiring,
    collaboration, a general question, not sure yet) and an optional
    message. `type` names the form by its page (`contact-us` by default).
    The reply is the same sentence whether the inquiry was stored or taken
    as a repeat, and an address sending more than the `contact_form`
    settings allow (five in fifteen minutes) gets `429`.
  - **The inbox.** List with search and filters (status, option, form,
    read, open only, dates), `GET /contact-inquiries/statistics` for the
    counts, and `GET /contact-inquiries/{id}`, which marks the inquiry
    read and logs every opening. `PATCH .../{id}/status` moves it along
    (new, contacted, in progress, converted, closed, spam) with an optional
    internal note; `PATCH .../{id}` corrects its details;
    `POST .../{id}/unread`, `DELETE` and `POST .../{id}/restore`.
  - **Who.** Admins hold every `inquiry.*` code, support reads and
    handles inquiries, and content editors read them. bwin also emailed the
    site's inbox and thanked the visitor; webify sends no email yet, so
    the inbox's unread count is how a new inquiry is seen.
- **The website** reads these without signing in:
  - `GET /api/v1/public/categories`, `/public/categories/{slug}` and
    `/public/category-types/{slug}`: active categories of active types only;
  - `/public/galleries` and `/public/galleries/{slug}`: active galleries only;
  - `/public/menus/{category_slug}`: an active navigation's tree. An
    inactive item is left out with everything under it.
  - `/public/lists/{category_slug}`: an active list with its active
    sublists, each with its active fields and items, every item's answers
    as `{field_key: value}`, typed. `search` filters the items.
  - `/public/posts`, `/public/posts/{slug}` and
    `/public/posts/{slug}/comments`: live posts of active categories
    (`category` takes a slug and includes its subcategories), with complete
    `seo` for the page's `<head>`, and approved comments with their replies.
  - `/public/settings`: every public setting as `{group: {key: value}}`,
    typed (an image as its URL), and `/public/settings/{group}` with each
    image's library file.
  - `/public/contact-form`: the options a contact form offers, named in
    the request language.

Change a model, then `python -m alembic revision --autogenerate -m "..."`,
read the result, and `python -m alembic check` to confirm nothing is left.

## Notifications

Ported from bwin's notifications, in the tables `notifications` and
`notification_recipients`.

- **Sending** (`/api/v1/notifications`, `notification.*`). `POST` writes a
  notification in the request language and resolves its audience in the
  same transaction: `global` reaches every active account, `role` the
  active holders of the roles in `target_ids`, `user` the accounts in
  `target_ids`. An unknown role or account is refused by id; an inactive
  account is skipped. A future `publish_at` schedules it, `expires_at`
  takes it out of the lists, and `image_media_id` is a library image.
- **Measuring.** The list filters by type, delivery, priority, author,
  active and dates. `GET /notifications/{id}` comes with its statistics,
  also at `.../statistics`: reads, details page views and archives, counted
  from the recipients. `.../recipients` lists who received it.
- **Changing.** `PATCH /notifications/{id}`: before publication anything,
  a new audience being resolved from scratch. Once published only
  `is_active`, `expires_at` and `priority`, and the wording in a language
  that has none of its own yet, which translates it. `DELETE` withdraws it
  from every list; `POST .../restore` brings it back as it was.
- **Your own** (`/api/v1/my-notifications`, any signed-in account): the
  list (unarchived by default, expired ones on request),
  `GET /unread-count` for the badge, `POST /mark-all-read`, and per
  notification `GET /{id}` (a read, and a details page visit unless
  `details_view=false`), `POST /{id}/mark-read`, `/archive` and
  `/unarchive`. A notification sent to someone else is not found.
- **Who.** Admins hold every `notification.*` code and support reads them;
  content editors have none. bwin's `notification.send` was not carried
  over: no route used it.
- **From the code.** `NotificationManager.send_event(SystemEvent.X, ...)`
  raises a system notification in its standard wording
  (`notifications.events.<event>.*`), in every language, inside the
  caller's transaction; it never commits and never raises. Nothing calls
  it yet, as in bwin.

## Newsletter

Ported from bwin's subscriptions, in a table named `subscriptions`.

- **Signing up** (`/api/v1/newsletter`, open to anyone).
  - `POST /newsletter/subscribe` takes an address, an optional name and
    `source` (where on the website the form was) and the language to
    write in (the request's by default). The address is `pending` until
    its confirmation link is followed; only the link's digest is stored.
  - **The reply is one sentence** whether the address is new, already on
    the list, or asking again within a minute of its last link, so the
    form cannot be used to test which addresses are known. A connection
    signing up more than the `newsletter` settings allow (five in fifteen
    minutes) gets `429`, counted alike whatever came of each signup.
  - `POST /newsletter/confirm` spends the link's token (once, within seven
    days); `POST /newsletter/unsubscribe` honours the token in every
    message's footer, which never expires and is derived from the
    subscription's id rather than stored. Unsubscribing twice is fine.
  - The links open the website's pages named by the
    `newsletter_confirm_path` and `newsletter_unsubscribe_path` settings,
    after `FRONTEND_URL`. Webify sends no email yet: outside production
    the confirmation link is written to the log.
- **The list** (`/api/v1/subscriptions`, `subscription.*`). Search and
  filters (status, source, language, mailable only),
  `GET /subscriptions/statistics`, `GET /subscriptions/{id}` and
  `GET /subscriptions/by-email/{email}` (deleted rows on request).
  `POST` adds an address already confirmed and sends nothing;
  `PATCH /{id}` corrects the address, name, source or language. The
  status moves only through `POST /{id}/subscribe`, `/unsubscribe` and
  `/bounced`, each logged. `DELETE` and `POST /{id}/restore`: a
  deleted row still holds its address, and signing up again revives it.
- **Who.** Admins and content editors hold every `subscription.*` code,
  as bwin's content manager does; support reads the list.

## Support tickets

Ported from bwin's support tickets, with its student as the **requester**
and its trainer as an **agent**; the tables are `support_tickets` and
`support_ticket_*`.

- **Raising** (`POST /support/tickets`, `ticket.create`). A ticket opens
  as `open` at `medium`, numbered `TKT-<year>-<000001>`; the requester
  cannot choose either. It may be filed under a category of the seeded
  **Support Ticket** type (`GET /support/categories`): technical, website,
  account, payment, general. The desk raises one for a customer with
  `POST /support/admin/tickets` (`ticket.assign`), choosing priority and
  assignee.
- **Who sees what.** One set of routes (`/support/tickets...`,
  `ticket.view`) serves everyone: a customer's grant is at `own` (the
  tickets raised by or for them), an agent's may be at `assigned`, the
  desk's at `all`; `ticket.view_all` and `ticket.assign` open the whole
  queue. A ticket out of reach is `404`, never `403`.
- **The thread.** `POST /support/tickets/{id}/reply` (`ticket.reply`)
  turns the ticket round: the desk answering leaves it
  `waiting_for_customer`, the requester answering hands it back
  (`in_progress`), and the requester writing on a resolved ticket reopens
  it. `POST .../internal-note` (`ticket.internal_note`) writes what the
  requester never sees, nor its trace on the timeline. Status moves,
  handovers and merges also appear in the thread as system lines, in the
  reader's language.
- **The workflow.** `PATCH .../status` (`ticket.status`) keeps to the
  lifecycle: a ticket never goes back to `open`, and `closed` is left only
  by a reopen. `PATCH .../assign` (only to active staff), `.../priority`,
  `.../category` and `.../escalate` (once, with a reason) each record the
  move in the ticket's history, timeline and the activity log. The
  requester, the assignee or the desk may `POST .../close` and
  `.../reopen`, within `support_ticket_reopen_days` of closing (7). A
  duplicate is merged into another (`POST .../merge`): its replies and
  files move, and it stays closed, pointing where they went.
- **Feedback.** The requester rates a resolved or closed ticket once,
  1 to 5 (`POST .../feedback`).
- **Files.** `POST .../attachments` takes a file the settings allow
  (type, `support_ticket_max_upload_mb`, `support_ticket_max_attachments`)
  whose first bytes match its type. Attachments are kept out of the media
  library, which the website serves publicly: they go under
  `PRIVATE_UPLOAD_DIR` and are served only by
  `GET /support/attachments/{id}/download`, which checks the caller's
  right to the ticket each time.
- **The desk.** `GET /support/my-tickets` and `/my-statistics` (an agent's
  own queue), `GET /support/admin/tickets` (`ticket.view_all`, with
  `unassigned`), `.../assignments` and `.../status-history`,
  `GET /support/reports` (`ticket.report`) and `/reports/export`
  (`ticket.export`, CSV in the reader's language, cells made inert for
  spreadsheets), `DELETE` and `POST .../restore` (`ticket.delete`).
- **Who.** Admins hold every `ticket.*` code; support all but
  `ticket.delete`; customers `ticket.view`, `ticket.create` and
  `ticket.reply` at `own`, as bwin's students.

## Announcements

Ported from bwin's announcements, in the tables `announcements` and
`announcement_roles`.

- **Writing** (`/api/v1/announcements`, `announcement.*`). An
  announcement goes in the `popup`, `header` or `footer` and shows
  `text` (its content) or an `image` from the media library, with an
  optional button (text and link together) and a link on the image.
  Links are paths or web, mail and phone addresses. The title, content
  and button text are written in the request language. It is shown to
  guests (`for_guests`), to the holders of the roles in `role_ids`, or
  both; at least one.
- **Switching on and off.** Saved switched off unless `is_active` says
  otherwise; `POST /{id}/activate` and `/deactivate` (`409` when there
  is nothing to do). Active, it needs what it shows. Each audience sees
  one active announcement per placement: activating one switches off
  any other in its placement that shares guests or a role, and logs it.
- **The image.** `POST /{id}/image` uploads into the library (also needs
  `media.create`), `PUT /{id}/image` takes a library image by id,
  `DELETE /{id}/image` lets go of it (`409` while an active image
  announcement shows it). The file stays in the library, and cannot go
  to the trash while a live announcement shows it.
- **Deleting.** `DELETE /{id}` switches it off as it goes;
  `POST /{id}/restore` brings it back switched off.
- **The website** (`GET /api/v1/public/announcements`) gets one
  announcement per placement, or `null`: a guest the guests' ones, a
  signed-in account those addressed to its roles (its highest role
  wins, then the latest activation), in the reader's language. A
  dismissal is the browser's to remember, by `id` and `updated_at`.
- **Who.** Admins and content editors hold every `announcement.*`
  code, as bwin's content manager does; support reads them.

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
