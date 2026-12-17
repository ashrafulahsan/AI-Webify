"""Every route declares who may call it - checked from the routers alone.

A route with no access declaration would be reachable by anyone signed in;
these read the mounted routers, so a new endpoint is checked the moment it
is added, with no database and no request.
"""

from app.api.v1.router import api_router
from app.modules.permissions.constants import all_permission_codes
from app.shared.access.audit import audit, collect, endpoint_catalogue
from app.shared.access.markers import RoutePolicy

API = "/api/v1"


# -- Declared -----------------------------------------------------------


def test_every_route_declares_its_access() -> None:
    """A new route needs a catalogue permission, or a deliberate marker."""
    problems = audit(api_router, set(all_permission_codes()), API)

    assert problems == [], "\n".join(problems)


def test_only_sign_in_health_translations_website_and_own_data_are_exempt() -> None:
    """Exempt routes: sign-in, health, wording, the website's reads, own data,
    and the contact form.

    `/public/...` is what the website reads without signing in; a route
    there must only ever return what any visitor may see. `/my-...` acts on
    the caller's own records: their activity, their comments and reactions,
    the notifications sent to them.
    `/contact-form` is where a visitor sends a message, rate limited, and
    `/newsletter` where one signs up (rate limited too), confirms and
    unsubscribes.
    """
    exempt = {RoutePolicy.PUBLIC, RoutePolicy.OWN_ACCOUNT}

    for record in collect(api_router, API):
        if record.policies <= exempt:
            assert record.path.startswith(
                (
                    f"{API}/auth",
                    f"{API}/health",
                    f"{API}/translations",
                    f"{API}/my-activity-logs",
                    f"{API}/my-post-comments",
                    f"{API}/my-post-reactions",
                    f"{API}/my-notifications",
                    f"{API}/public/",
                    f"{API}/contact-form",
                    f"{API}/newsletter",
                )
            ), f"{record.label} is exempt from permissions; should it be?"


def test_admin_routes_name_their_permission() -> None:
    by_key = {(r.method, r.path): r for r in collect(api_router, API)}

    assert by_key["GET", f"{API}/users"].codes == {"user.view"}
    assert by_key["PUT", f"{API}/users/{{user_id}}/roles"].codes == {"role.assign"}
    assert by_key["PATCH", f"{API}/translations/entries/{{translation_id}}"].codes == {
        "translation.update"
    }
    assert by_key["GET", f"{API}/activity-logs"].codes == {"activity_log.view"}
    assert by_key["DELETE", f"{API}/categories/{{category_id}}"].codes == {
        "category.view",
        "category.delete",
    }
    # Uploading a category's picture adds it to the media library too.
    assert by_key["POST", f"{API}/categories/{{category_id}}/image"].codes == {
        "category.view",
        "category.update",
        "media.create",
    }
    # Choosing checks `media.view` in the service, at the caller's scope.
    assert by_key["PUT", f"{API}/categories/{{category_id}}/image"].codes == {
        "category.view",
        "category.update",
    }
    assert by_key["GET", f"{API}/media/picker"].codes == {"media.view"}
    assert by_key["GET", f"{API}/media/picker/options"].codes == {"media.view"}
    assert by_key["DELETE", f"{API}/media/{{media_id}}"].codes == {
        "media.view",
        "media.delete",
    }
    assert by_key["PUT", f"{API}/galleries/{{gallery_id}}/items"].codes == {
        "gallery.view",
        "gallery.update",
    }
    assert by_key["GET", f"{API}/menus/categories"].codes == {"menu.view"}
    assert by_key["PUT", f"{API}/menus/{{menu_id}}/parent"].codes == {
        "menu.view",
        "menu.update",
    }
    assert by_key["POST", f"{API}/menus/{{menu_id}}/image"].codes == {
        "menu.view",
        "menu.update",
        "media.create",
    }
    assert by_key["PUT", f"{API}/menus/{{menu_id}}/image"].codes == {
        "menu.view",
        "menu.update",
    }
    assert by_key["POST", f"{API}/menus/{{menu_id}}/restore"].codes == {
        "menu.view",
        "menu.delete",
    }
    # Filling a list in needs its form, which `list.view` alone gives.
    assert by_key["GET", f"{API}/lists"].codes == {"list.view"}
    assert by_key["GET", f"{API}/lists/{{list_category_id}}/form"].codes == {
        "list.view"
    }
    assert by_key["POST", f"{API}/list-items"].codes == {"list.view", "list.create"}
    assert by_key["POST", f"{API}/list-items/{{item_id}}/image"].codes == {
        "list.view",
        "list.update",
        "media.create",
    }
    assert by_key["PUT", f"{API}/list-items/{{item_id}}/image"].codes == {
        "list.view",
        "list.update",
    }
    assert by_key["POST", f"{API}/list-items/{{item_id}}/restore"].codes == {
        "list.view",
        "list.delete",
    }
    assert by_key["GET", f"{API}/list-fields"].codes == {"list_field.view"}
    assert by_key["PATCH", f"{API}/list-fields/{{field_id}}"].codes == {
        "list_field.view",
        "list_field.update",
    }
    assert by_key["DELETE", f"{API}/list-fields/{{field_id}}"].codes == {
        "list_field.view",
        "list_field.delete",
    }


def test_the_contact_form_and_the_newsletter_are_the_only_public_writes() -> None:
    """A visitor's writes outside sign-in: `POST /contact-form` and the
    newsletter's signup, confirmation and unsubscribe, open to anyone."""
    writes = {
        (record.method, record.path)
        for record in collect(api_router, API)
        if record.policies == {RoutePolicy.PUBLIC}
        and record.method != "GET"
        and not record.path.startswith(f"{API}/auth")
    }

    assert writes == {
        ("POST", f"{API}/contact-form"),
        ("POST", f"{API}/newsletter/subscribe"),
        ("POST", f"{API}/newsletter/confirm"),
        ("POST", f"{API}/newsletter/unsubscribe"),
    }


def test_the_inbox_names_its_permissions() -> None:
    by_key = {(r.method, r.path): r for r in collect(api_router, API)}
    inquiry = f"{API}/contact-inquiries/{{inquiry_id}}"

    assert by_key["GET", f"{API}/contact-inquiries"].codes == {"inquiry.view"}
    # Opening one marks it read, but reading is all it takes.
    assert by_key["GET", inquiry].codes == {"inquiry.view"}
    assert by_key["PATCH", f"{inquiry}/status"].codes == {
        "inquiry.view",
        "inquiry.update",
    }
    assert by_key["POST", f"{inquiry}/restore"].codes == {
        "inquiry.view",
        "inquiry.delete",
    }


def test_notifications_name_their_permissions() -> None:
    by_key = {(r.method, r.path): r for r in collect(api_router, API)}
    notification = f"{API}/notifications/{{notification_id}}"

    assert by_key["GET", f"{API}/notifications"].codes == {"notification.view"}
    assert by_key["POST", f"{API}/notifications"].codes == {
        "notification.view",
        "notification.create",
    }
    assert by_key["PATCH", notification].codes == {
        "notification.view",
        "notification.update",
    }
    assert by_key["POST", f"{notification}/restore"].codes == {
        "notification.view",
        "notification.delete",
    }


def test_the_newsletter_list_names_its_permissions() -> None:
    by_key = {(r.method, r.path): r for r in collect(api_router, API)}
    subscription = f"{API}/subscriptions/{{subscription_id}}"

    assert by_key["GET", f"{API}/subscriptions"].codes == {"subscription.view"}
    assert by_key["GET", f"{API}/subscriptions/by-email/{{email}}"].codes == {
        "subscription.view"
    }
    assert by_key["POST", f"{API}/subscriptions"].codes == {
        "subscription.view",
        "subscription.create",
    }
    for path in (subscription, f"{subscription}/subscribe", f"{subscription}/bounced"):
        method = "PATCH" if path == subscription else "POST"
        assert by_key[method, path].codes == {
            "subscription.view",
            "subscription.update",
        }
    assert by_key["POST", f"{subscription}/restore"].codes == {
        "subscription.view",
        "subscription.delete",
    }


def test_the_newsletter_needs_no_account() -> None:
    """Signing up, confirming and unsubscribing are for visitors: public,
    with no permission, and writes only."""
    newsletter = [
        record
        for record in collect(api_router, API)
        if record.path.startswith(f"{API}/newsletter")
    ]

    assert len(newsletter) == 3
    for record in newsletter:
        assert record.policies == {RoutePolicy.PUBLIC}, record.label
        assert record.codes == set(), record.label
        assert record.method == "POST", record.label


def test_your_own_notifications_need_only_an_account() -> None:
    """Every account reads what was sent to it; no permission is involved,
    and the routes act on the caller's own rows only."""
    mine = [
        record
        for record in collect(api_router, API)
        if record.path.startswith(f"{API}/my-notifications")
    ]

    assert len(mine) == 7
    for record in mine:
        assert record.policies == {RoutePolicy.OWN_ACCOUNT}, record.label
        assert record.codes == set(), record.label


def test_the_website_routes_are_reads() -> None:
    """Nothing under `/public` may change data: it needs no sign-in."""
    for record in collect(api_router, API):
        if record.path.startswith(f"{API}/public/"):
            assert record.method == "GET", f"{record.label} writes without sign-in"
            assert record.policies == {RoutePolicy.PUBLIC}, record.label


# -- Catalogue ----------------------------------------------------------


def test_the_catalogue_lists_every_documented_operation() -> None:
    """The roles screen's endpoint list and the OpenAPI schema agree."""
    from app.main import app

    documented = {
        (method.upper(), path)
        for path, methods in app.openapi()["paths"].items()
        for method in methods
        if path.startswith(API)
    }
    catalogued = {
        (entry.method, entry.path) for entry in endpoint_catalogue(api_router, API)
    }

    assert documented == catalogued


def test_every_code_a_route_needs_is_a_system_permission() -> None:
    """A guard naming a code nobody can be granted locks everyone out."""
    known = set(all_permission_codes())

    for entry in endpoint_catalogue(api_router, API):
        assert set(entry.codes) <= known, f"{entry.method} {entry.path}: {entry.codes}"


def test_every_system_permission_guards_a_route() -> None:
    """The other half: a declared code no route uses has nothing to grant.

    At startup such a permission is removed from the database, so leaving it
    in SYSTEM_PERMISSIONS would only have the seed put it back each time.
    After removing an endpoint, remove its code there too (and its labels in
    app/locales) if no other route is guarded by it.
    """
    used = {
        code for entry in endpoint_catalogue(api_router, API) for code in entry.codes
    }

    assert sorted(set(all_permission_codes()) - used) == []


def test_permission_routes_need_a_code_and_open_routes_none() -> None:
    for entry in endpoint_catalogue(api_router, API):
        if entry.access in {RoutePolicy.PERMISSION, RoutePolicy.SELF_SERVICE}:
            assert entry.codes, f"{entry.method} {entry.path} names no permission"
        else:
            assert not entry.codes, f"{entry.method} {entry.path}"
