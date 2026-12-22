"""Settings pages: the home page, modules, approval chains and the audit log. People and roles are in `views_people.py`.

Who sees what (docs/security/permission-matrix.md): the home page, people, approval chains (read) and the audit log are open to the
office portal and the admin portal; modules are for the super admin only; approval chains are changed by the Dean only.
"""
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render

from . import approvals, audit, audit_access, roles
from .forms import ApprovalStepForm
from .models import ApprovalPolicy, ApprovalStep, AuditEvent, ModuleFlag
from .modules import registry
from .notify import notify
from .permissions import portal_view, require

PORTALS = ("office", "admin")
LOCKED_MODULES = frozenset({"core", "academics", "people"})  # the rest of the site stands on them: never switched off (the Modules page shows no switch)


def _can_edit_chains(user):
    """Only the Dean changes approval chains. The super admin reads them and is told when the Dean changes one."""
    return user.has_role("dean")


@portal_view(PORTALS)
def settings_home(request):
    admin = request.portal == "admin"
    cards = [
        {"title": "People and roles", "text": "Invite staff and students, give roles, limit them to a programme or a body.", "url": "core:settings_people", "icon": "users"},
        {"title": "Approval chains", "text": "Who approves hall bookings, certificates and leave, step by step." + (" Only the Dean changes a chain." if admin else ""), "url": "core:settings_approvals", "icon": "route"},
        {"title": "Leavers", "text": "People who have left or will leave: accounts switched off, roles ended, every record kept.", "url": "core:settings_leavers", "icon": "door-open"},
        {"title": "Audit log", "text": "Every change, approval, export and view of restricted data.", "url": "core:settings_audit", "icon": "scroll"},
    ]
    if request.user.has_role("dean", "super_admin"):
        cards.append({"title": "Account requests", "text": "Approve or turn down a two-step reset or a change of sign-in email. It is never your own request.", "url": "core:account_requests", "icon": "shield-check"})
    if admin:
        cards.insert(2, {"title": "Modules", "text": "Switch whole features on or off. Menus update by themselves.", "url": "core:settings_modules", "icon": "blocks"})
    extra = [
        {"label": item.label, "url": item.url(), "icon": item.icon}
        for title, items in registry.nav_for(request.user, request.portal)
        if title == "Settings"
        for item in items
        if not item.url().startswith("/portal/settings/")
    ]
    return render(request, "core/settings/home.html", {"cards": cards, "extra": extra})


@portal_view("admin")
def modules(request):
    if request.method == "POST":
        key = request.POST.get("key")
        module = registry.get(key)
        require(module is not None and key not in LOCKED_MODULES, "This module cannot be switched off.")
        flag, _ = ModuleFlag.objects.get_or_create(key=key)
        before = flag.enabled
        flag.enabled = request.POST.get("enabled") == "on"
        flag.save()
        registry.forget_flags()
        audit.log("update", flag, summary=f"Module {module.title} switched {'on' if flag.enabled else 'off'}",
                  changes={"before": {"enabled": before}, "after": {"enabled": flag.enabled}})
        if request.htmx:
            return render(request, "core/settings/partials/module_row.html", {"m": _module_row(module), "is_admin": True})
        messages.success(request, f"{module.title} switched {'on' if flag.enabled else 'off'}.")
        return redirect("core:settings_modules")
    rows = [_module_row(m) for m in registry.all()]
    return render(request, "core/settings/modules.html", {"rows": rows, "is_admin": True})


def _module_row(module):
    return {
        "key": module.key,
        "title": module.title,
        "description": module.description,
        "depends_on": module.depends_on,
        "enabled": registry.is_enabled(module.key),
        "events": module.events_emitted(),
        "locked": module.key in LOCKED_MODULES,
    }


@portal_view(PORTALS)
def approval_policies(request):
    policies = ApprovalPolicy.objects.prefetch_related("steps__role")
    return render(request, "core/settings/approvals.html", {"policies": policies, "can_edit": _can_edit_chains(request.user)})


def _tell_admins_of_chain_change(request, policy, what):
    """Every current super admin is told (by notification and email) when the Dean changes an approval chain."""
    notify([u for u in roles.holders("super_admin") if u.pk != request.user.pk], f"Approval chain changed: {policy.name}",
           f"{request.user} changed the approval chain \"{policy.name}\": {what}.",
           link=f"/portal/settings/approvals/{policy.pk}/", kind="roles", email=True)


def _steps_text(policy):
    """The steps of a chain as plain lines, for the before and after of an audit entry."""
    return [f"{s.order}. {s.label} ({s.role.name}, {s.get_scope_display()})" for s in policy.steps.select_related("role").order_by("order")]


@portal_view(PORTALS)
def approval_policy(request, pk):
    policy = get_object_or_404(ApprovalPolicy, pk=pk)
    can_edit = _can_edit_chains(request.user)
    form = ApprovalStepForm(request.POST or None, initial={"order": policy.steps.count() + 1})
    if request.method == "POST":
        require(can_edit, "Only the Dean can change approval chains.")
        action = request.POST.get("action")
        if action == "remove":
            step = get_object_or_404(ApprovalStep, pk=request.POST.get("step"), policy=policy)
            waiting = approvals.requests_waiting_at(step)
            if waiting:
                messages.error(request, f"The step \"{step.label}\" was not removed: {waiting} request{'s are' if waiting != 1 else ' is'} "
                                        "waiting at it. Let them be decided first, then remove the step.")
                return redirect("core:settings_approval_policy", pk=pk)
            before, label = _steps_text(policy), step.label
            step.delete()
            audit.log("update", policy, summary=f"Step removed: {label}", changes={"before": before, "after": _steps_text(policy)})
            _tell_admins_of_chain_change(request, policy, f"the step \"{label}\" was removed")
            messages.success(request, "Step removed.")
            return redirect("core:settings_approval_policy", pk=pk)
        if form.is_valid():
            step = form.save(commit=False)
            step.policy = policy
            if policy.steps.filter(order=step.order).exists():
                form.add_error("order", "Another step already has this number.")
            else:
                before = _steps_text(policy)
                step.save()
                audit.log("update", policy, summary=f"Step added: {step.label}", changes={"before": before, "after": _steps_text(policy)})
                _tell_admins_of_chain_change(request, policy, f"the step \"{step.label}\" ({step.role.name}) was added")
                messages.success(request, "Step added.")
                return redirect("core:settings_approval_policy", pk=pk)
    return render(request, "core/settings/approval_policy.html", {"policy": policy, "form": form, "can_edit": can_edit})


@portal_view(PORTALS)
def audit_log(request):
    rows = audit_access.visible_events(request.user, AuditEvent.objects.select_related("actor"))  # conduct, rights-request and consent rows are not for every reader
    action = request.GET.get("action", "")
    q = request.GET.get("q", "").strip()
    if action:
        rows = rows.filter(action=action)
    if q:
        rows = rows.filter(Q(summary__icontains=q) | Q(actor__email__icontains=q) | Q(object_type__icontains=q))
    page = Paginator(rows, 50).get_page(request.GET.get("page"))
    return render(request, "core/settings/audit.html", {"page": page, "action": action, "q": q, "actions": AuditEvent.ACTIONS})
