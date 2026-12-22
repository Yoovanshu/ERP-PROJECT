"""Every change made in the maintainer admin (/django-admin/) and in the website editor (/cms/) is also written to the audit log.

`AuditedAdminMixin` goes on a ModelAdmin class. It keeps Django's own admin history and adds one `admin_change` audit event for each
addition, change and deletion, with a summary and the before and after values where the form gives them (`audit.diff`, which writes a
restricted-looking field as "[hidden]"). `cover_registered_admins` puts the mixin on every admin class that is registered, whoever
registered it (Django's Group, taggit's Tag and so on), and `core/admin.py` runs it just before the admin's URLs are built, when every
registration is in. `install_wagtail_hook` does the same for the website editor: Wagtail's log of page, image, document and snippet
actions is wrapped so that each entry also becomes a `cms_change` audit event.

Not covered: Wagtail's group and permission screens (Wagtail writes no log entry for them; the user list is switched off in this
project, see modules/website/wagtail_users.py) and anything done straight in the database.
"""
from django.forms.models import model_to_dict

from . import audit

COMMENT_ACTIONS = ("wagtail.comments.",)  # editors' comments are conversation, not changes to content


def _label(obj):
    return f"{obj._meta.verbose_name} '{obj}'"


class AuditedAdminMixin:
    """Add to a ModelAdmin: each add, change and delete also writes an `admin_change` audit event."""

    def _pending(self, request):
        """What the form said about the object being saved now, kept on the request until log_addition or log_change picks it up."""
        if not hasattr(request, "_fcb_admin_changes"):
            request._fcb_admin_changes = {"form": None, "inlines": []}
        return request._fcb_admin_changes

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if change:
            before = {name: form.initial.get(name) for name in form.changed_data}
            after = {name: form.cleaned_data.get(name) for name in form.changed_data}
        else:
            before, after = {}, {name: form.cleaned_data.get(name) for name in form.fields}
        self._pending(request)["form"] = audit.diff(before, after)

    def save_formset(self, request, form, formset, change):
        super().save_formset(request, form, formset, change)
        for inline_form in formset.forms:
            if not inline_form.has_changed() or not hasattr(inline_form, "cleaned_data"):
                continue
            removed = bool(formset.can_delete and formset._should_delete_form(inline_form))
            names = inline_form.changed_data
            entry = audit.diff({n: inline_form.initial.get(n) for n in names}, {n: inline_form.cleaned_data.get(n) for n in names})
            entry.update({"inline": inline_form.instance._meta.label, "id": str(inline_form.instance.pk or ""), "removed": removed})
            self._pending(request)["inlines"].append(entry)

    def _record(self, request, obj, what):
        pending = self._pending(request)
        changes = dict(pending["form"] or {"before": {}, "after": {}})
        if pending["inlines"]:
            changes["inlines"] = pending["inlines"]
        request._fcb_admin_changes = {"form": None, "inlines": []}
        audit.log("admin_change", obj, summary=f"{what} {_label(obj)} in the maintainer admin", changes=changes, actor=request.user)

    def log_addition(self, request, obj, message):
        entry = super().log_addition(request, obj, message)
        self._record(request, obj, "Added")
        return entry

    def log_change(self, request, obj, message):
        entry = super().log_change(request, obj, message)
        self._record(request, obj, "Changed")
        return entry

    def log_deletions(self, request, queryset):
        """Called before the objects are deleted (one object, or many from the list page's "delete selected")."""
        rows = list(queryset)  # read now: the queryset would be empty after the deletion
        entries = super().log_deletions(request, queryset)
        for obj in rows:
            snapshot = model_to_dict(obj)
            audit.log("admin_change", obj, summary=f"Deleted {_label(obj)} in the maintainer admin",
                      changes=audit.diff(snapshot, {}), actor=request.user)
        return entries


def cover_registered_admins(site):
    """Put `AuditedAdminMixin` on every admin class registered on `site` that does not have it yet. Safe to call again."""
    for model, model_admin in list(site._registry.items()):
        if isinstance(model_admin, AuditedAdminMixin):
            continue
        cls = model_admin.__class__
        audited = type(cls.__name__, (AuditedAdminMixin, cls), {"__module__": cls.__module__})
        site._registry[model] = audited(model, site)
    return site


def install_wagtail_hook():
    """Wrap Wagtail's central log function so each page, image, document and snippet action also becomes a `cms_change` audit event."""
    from wagtail import log_actions

    registry = log_actions.registry
    if getattr(registry.log, "fcb_audited", False):
        return
    original = registry.log

    def log_and_audit(instance, action, user=None, uuid=None, **kwargs):
        entry = original(instance, action, user=user, uuid=uuid, **kwargs)
        if entry is not None and not str(action).startswith(COMMENT_ACTIONS):
            who = user or log_actions.get_active_log_context().user
            audit.log("cms_change", instance, summary=f"Website editor: {action} on {_label(instance)}"[:255],
                      changes={"wagtail_action": str(action)}, actor=who if getattr(who, "pk", None) else None)
        return entry

    log_and_audit.fcb_audited = True
    registry.log = log_and_audit
