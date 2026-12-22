"""The Wagtail group "Website editors", and who is in it.

Wagtail checks Django permissions, not our roles. So that the role `website_editor` (and `super_admin`) really opens `/cms/`, the
people who hold either role today are members of one Wagtail group, and that group holds exactly the permissions an editor needs:
the admin itself, pages under the root page (add, change, publish, lock, unlock), images and documents in the root collection
(add, change, choose), and the public snippets (journal and magazine issues, site settings, brand and media settings, videos, faculty and staff directory,
notices, programmes, which an editor changes but never adds) without deleting. Nothing about accounts, passwords or groups.

The membership follows the role: `core.services.assign_role` and `end_role` publish `role.changed`, `handlers.py` calls
`sync_user`, and the scheduled job `sync_all` catches roles that began or ended by date. `core/security.py` also checks the
role itself on every request to `/cms/`, so a role that ended by date is refused even before the next sync.

Every function takes the app registry, so the data migration (which has only historical models) and the running site share one
code path. All of it is safe to run twice.
"""
from django.apps import apps as live_apps
from django.conf import settings
from django.db.models import Q
from django.utils import timezone

GROUP_NAME = "Website editors"
EDITOR_ROLES = ("website_editor", "super_admin")

PAGE_ACTIONS = ("add", "change", "publish", "lock", "unlock")  # Wagtail's page permissions: codename "<action>_page"
COLLECTION_PERMISSIONS = [  # (app, model, actions) given on the root collection
    ("wagtailimages", "image", ("add", "change", "choose")),
    ("wagtaildocs", "document", ("add", "change", "choose")),
]
SNIPPET_MODELS = [  # (app, model): the snippets an editor may add, change and view (never delete)
    ("website", "journalissue"), ("website", "magazineissue"), ("website", "sitesettings"), ("website", "brandsettings"), ("website", "videoclip"),
    ("people", "faculty"), ("people", "staff"), ("notices", "notice"), ("academics", "programme"),
]
SNIPPET_ACTIONS = ("add", "change", "view")
NOT_ADDED = [("academics", "programme")]  # (app, model): an editor corrects these but never adds one (a programme steers the whole ERP)


def _permission(apps, app_label, model, codename):
    """The Permission row for (app, model, codename), created when it does not exist yet (a fresh database has none before its first
    `post_migrate`, which is when Django normally creates them)."""
    content_type, _ = apps.get_model("contenttypes", "ContentType").objects.get_or_create(app_label=app_label, model=model)
    permission, _ = apps.get_model("auth", "Permission").objects.get_or_create(
        content_type=content_type, codename=codename, defaults={"name": f"Can {codename.split('_')[0]} {model}"})
    return permission


def ensure_group(apps=live_apps):
    """Create the group "Website editors" with its permissions if anything is missing, and return it. Never removes a permission
    that someone else added by hand, except the one the group must not hold (adding a programme: `NOT_ADDED`)."""
    group, _ = apps.get_model("auth", "Group").objects.get_or_create(name=GROUP_NAME)
    wanted = [_permission(apps, "wagtailadmin", "admin", "access_admin")]
    wanted += [_permission(apps, app, model, f"{action}_{model}") for app, model in SNIPPET_MODELS for action in SNIPPET_ACTIONS
               if action != "add" or (app, model) not in NOT_ADDED]
    group.permissions.add(*wanted)
    group.permissions.remove(*[_permission(apps, app, model, f"add_{model}") for app, model in NOT_ADDED])  # given in an earlier version, taken back here
    root_page = apps.get_model("wagtailcore", "Page").objects.filter(depth=1).first()
    if root_page is not None:
        page_permission = apps.get_model("wagtailcore", "GroupPagePermission")
        for action in PAGE_ACTIONS:
            page_permission.objects.get_or_create(group=group, page=root_page, permission=_permission(apps, "wagtailcore", "page", f"{action}_page"))
    root_collection = apps.get_model("wagtailcore", "Collection").objects.filter(depth=1).first()
    if root_collection is not None:
        collection_permission = apps.get_model("wagtailcore", "GroupCollectionPermission")
        for app, model, actions in COLLECTION_PERMISSIONS:
            for action in actions:
                collection_permission.objects.get_or_create(
                    group=group, collection=root_collection, permission=_permission(apps, app, model, f"{action}_{model}"))
    return group


def editor_ids(apps=live_apps, today=None):
    """The ids of the accounts that hold `website_editor` or `super_admin` today (a Django superuser counts as a super admin)."""
    today = today or timezone.localdate()
    rows = apps.get_model("core", "RoleAssignment").objects.filter(
        Q(valid_from__isnull=True) | Q(valid_from__lte=today), Q(valid_until__isnull=True) | Q(valid_until__gte=today),
        role_id__in=EDITOR_ROLES)
    user_model = apps.get_model(settings.AUTH_USER_MODEL)
    return set(user_model.objects.filter(Q(pk__in=rows.values("user_id")) | Q(is_superuser=True)).values_list("pk", flat=True))


def sync_user(user_id, apps=live_apps):
    """Put one account in the group if it holds an editor role today, and take it out if it does not. Returns True for "in"."""
    group = ensure_group(apps)
    user_model = apps.get_model(settings.AUTH_USER_MODEL)
    user = user_model.objects.filter(pk=user_id).first()
    if user is None:
        return False
    wants = user.pk in editor_ids(apps)
    is_member = group.user_set.filter(pk=user.pk).exists()
    if wants and not is_member:
        group.user_set.add(user)
    elif is_member and not wants:
        group.user_set.remove(user)
    return wants


def sync_all(apps=live_apps):
    """Make the group's members exactly the people who hold an editor role today. Returns "added N, removed M" (the job's report)."""
    group = ensure_group(apps)
    wanted = editor_ids(apps)
    members = set(group.user_set.values_list("pk", flat=True))
    user_model = apps.get_model(settings.AUTH_USER_MODEL)
    group.user_set.add(*user_model.objects.filter(pk__in=wanted - members))
    group.user_set.remove(*user_model.objects.filter(pk__in=members - wanted))
    return f"added {len(wanted - members)}, removed {len(members - wanted)}"
