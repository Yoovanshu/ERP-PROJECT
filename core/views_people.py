"""Settings, people and roles: find a person, invite someone, give or end a role, switch an account, resend the sign-in link.

Open to the office portal and the admin portal. Who may do each act is decided in `core.services.can_grant` (roles) and
`core.accounts.can_manage` (switch off or on, resend), not here: this module only asks, shows the reason and calls the service.
"""
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import accounts, audit_access, invitations, lifecycle, scopes
from . import services as account_services
from .forms import InviteForm, OffboardForm, ReactivateForm, RoleAssignmentForm
from .models import AuditEvent, Offboarding, Role, RoleAssignment, User
from .permissions import portal_view, require
from .templatetags.core_tags import fulldate

PORTALS = ("office", "admin")
JOINED_NOTE = "This person has already set up their account. They can use Forgot your password."


@portal_view(PORTALS)
def people(request):
    q = request.GET.get("q", "").strip()
    role = request.GET.get("role", "")
    rows = User.objects.all().prefetch_related("role_assignments__role")
    if q:
        rows = rows.filter(Q(email__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q))
    if role:
        rows = rows.filter(role_assignments__role_id=role).distinct()
    page = Paginator(rows.order_by("first_name", "last_name"), 40).get_page(request.GET.get("page"))
    template = "core/settings/partials/people_rows.html" if request.htmx and request.GET.get("partial") else "core/settings/people.html"
    return render(request, template, {"page": page, "q": q, "role": role, "roles": Role.objects.all()})


@portal_view(PORTALS)
def invite(request):
    """Create an account (or find the one with this email) and give it a role the signed-in person is allowed to give."""
    form = InviteForm(request.POST or None, actor=request.user)
    form.fields["scope_id"].widget.attrs["list"] = "scope-options"
    shown = {"scope_groups": RoleAssignmentForm.all_scope_choices()}
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        existing = User.objects.filter(email=data["email"]).first()
        if not account_services.can_grant(request.user, data["role"].key, existing):
            form.add_error("role", "You cannot give this role to this person.")
        else:
            try:
                with transaction.atomic():
                    user, created = account_services.get_or_create_user(data["email"], data["first_name"], data["last_name"])
                    account_services.assign_role(user, data["role"].key, data["scope_type"], data["scope_id"], by=request.user)
            except ValueError as problem:
                form.add_error("scope_id", str(problem))
            else:
                messages.success(request, f"{user.full_name or user.email} {'invited' if created else 'updated'}.")
                link = None
                if data["send_email"] and (created or accounts.can_manage(request.user, user)[0]):
                    link = account_services.send_invite(user, by=request.user)  # only ever to the account's own email address
                if not settings.FCB.get("DEMO_MODE") or link is None:
                    return redirect("core:settings_person", pk=user.pk)
                return render(request, "core/settings/invite.html", {"form": InviteForm(actor=request.user), "link": link, "invited": user, **shown})
    return render(request, "core/settings/invite.html", {"form": form, "link": None, **shown})


@portal_view(PORTALS)
def person(request, pk):
    person = get_object_or_404(User, pk=pk)
    form = RoleAssignmentForm(request.POST or None, actor=request.user, target=person)
    can_manage, manage_reason = accounts.can_manage(request.user, person)
    offboard_form, reactivate_form = OffboardForm(), ReactivateForm()
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "offboard":
            offboard_form = OffboardForm(request.POST)
            if offboard_form.is_valid():
                try:
                    row = lifecycle.offboard(person, request.user, offboard_form.cleaned_data["reason"], offboard_form.cleaned_data["leaving_on"])
                except ValueError as problem:
                    messages.error(request, str(problem))
                else:
                    messages.success(request, "Offboarded. The account is switched off and every role has ended." if row.done_at
                                     else f"Leaving scheduled. The account is switched off on {fulldate(row.leaving_on)}.")
                return redirect("core:settings_person", pk=pk)
        elif action == "reactivate":
            reactivate_form = ReactivateForm(request.POST)
            if reactivate_form.is_valid():
                try:
                    lifecycle.reactivate(person, request.user, reactivate_form.cleaned_data["reason"])
                except ValueError as problem:
                    messages.error(request, str(problem))
                else:
                    messages.success(request, "Account switched on again. Old roles were not brought back: give roles again where needed.")
                return redirect("core:settings_person", pk=pk)
        elif action == "cancel_leaving":
            try:
                row = get_object_or_404(Offboarding, pk=request.POST.get("leaving"), user=person)
            except (ValidationError, ValueError) as bad_id:
                raise Http404("No such leaving.") from bad_id
            try:
                lifecycle.cancel_scheduled(row, request.user)
            except ValueError as problem:
                messages.error(request, str(problem))
            else:
                messages.success(request, "Leaving called off.")
            return redirect("core:settings_person", pk=pk)
        elif action == "add_role" and form.is_valid():
            data = form.cleaned_data
            require(account_services.can_grant(request.user, data["role"].key, person), "You cannot give this role to this person.")
            try:
                account_services.assign_role(person, data["role"].key, data["scope_type"], data["scope_id"],
                                             data["valid_from"], data["valid_until"], by=request.user)
            except ValueError as problem:
                form.add_error("scope_id", str(problem))
            else:
                messages.success(request, f"Role added: {data['role'].name}.")
                return redirect("core:settings_person", pk=pk)
        elif action == "resend":
            if can_manage and invitations.has_joined(person):  # the button is hidden for them, so this is an old page or a hand-made request
                messages.error(request, JOINED_NOTE)
                return redirect("core:settings_person", pk=pk)
            link = accounts.resend_link(request.user, person)  # PermissionDenied (403) when the rules refuse it
            messages.success(request, f"Sign-in link sent to {person.email}." + (f" Demo link: {link}" if link else ""))
            return redirect("core:settings_person", pk=pk)
        elif action == "toggle_active":
            try:
                now_on = accounts.switch_active(request.user, person)
            except ValueError as problem:
                messages.error(request, str(problem))
            else:
                messages.success(request, f"Account {'switched on' if now_on else 'switched off'}.")
            return redirect("core:settings_person", pk=pk)
        elif action not in ("add_role", "resend", "toggle_active"):
            raise PermissionDenied("Unknown action.")
    assignments = [
        {"a": a, "scope": scopes.label(a.scope_type, a.scope_id), "can_end": account_services.can_grant(request.user, a.role_id, person)}
        for a in person.role_assignments.select_related("role").order_by("-valid_until", "role__name")
    ]
    events = audit_access.visible_events(request.user, AuditEvent.objects.filter(Q(actor=person) | Q(object_type="core.User", object_id=str(person.pk))))[:15]
    leavings = list(person.offboardings.select_related("by"))
    link_code, link_label, link_detail = invitations.status_of(person)
    return render(request, "core/settings/person.html", {
        "person": person, "assignments": assignments, "form": form, "events": events,
        "can_manage": can_manage, "manage_reason": manage_reason, "can_add_role": form.fields["role"].queryset.exists(),
        "offboard_form": offboard_form, "reactivate_form": reactivate_form, "leavings": leavings,
        "has_joined": invitations.has_joined(person), "joined_note": JOINED_NOTE,
        "scheduled": next((row for row in leavings if row.state == "scheduled"), None),
        "was_offboarded": any(row.state == "done" and not row.reactivated_at for row in leavings),
        "link": {"code": link_code, "label": link_label, "detail": link_detail, "tone": invitations.STATUS_TONES[link_code]},
    })


@portal_view(PORTALS)
@require_POST
def end_role(request, pk):
    assignment = get_object_or_404(RoleAssignment, pk=pk)
    require(account_services.can_grant(request.user, assignment.role_id, assignment.user), "You cannot end this role.")
    try:
        account_services.end_role(assignment, by=request.user)
    except ValueError as problem:
        messages.error(request, str(problem))
    else:
        messages.success(request, f"{assignment.role.name} ended for {assignment.user}.")
    return redirect("core:settings_person", pk=assignment.user_id)
