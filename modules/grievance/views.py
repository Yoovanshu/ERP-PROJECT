"""Grievances: the public form and tracking page, the portal pages for the person who raised one,
the committee's queue and ticket page. Research ethics: applying, following, and the review."""
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache

from core import throttle
from core.permissions import portal_view, require

from . import services, tracking
from .forms import EthicsDecisionForm, EthicsForm, GrievanceForm, TrackForm
from .models import EthicsApplication, Grievance


def _categories(form):
    """Radio buttons of the category field with their icon, colour and description."""
    return [(radio, *Grievance.LOOKS.get(radio.data["value"], Grievance.LOOKS["other"])) for radio in form["category"]]


def _submit(request, form):
    data = form.cleaned_data
    return services.submit(data["category"], data["subject"], data["description"], user=request.user, name=data.get("name", ""),
                           email=data.get("email", ""), anonymous=data["anonymous"], upload=data.get("attachment"))


def _receipt_now(request, item):
    """The receipt of an anonymous grievance raised by a signed-in person, in the reply to their post. NOTHING goes in the session: it would sit
    beside the account's number in the session store and tie the person to a grievance that stores no account. The page is not cached."""
    response = render(request, "grievance/received.html", {"receipt": {"ticket": item.ticket_no}, "code": item.plain_access_code, "item": item,
                                                           "kept_here": False})
    response["Cache-Control"] = "no-store, private"
    return response


# --- public ---------------------------------------------------------------------------------------

def public_form(request):
    signed_in = request.user.is_authenticated
    form = GrievanceForm(request.POST or None, request.FILES or None, signed_in=signed_in)
    if request.method == "POST":
        if throttle.too_many(request, "grievance", limit=8, seconds=3600):
            messages.error(request, "Too many grievances from this connection in an hour. Please try again later, or write to the office.")
        elif form.is_valid():
            if form.is_spam:
                return redirect("grievance:public")
            try:
                item = _submit(request, form)
            except services.GrievanceProblem as exc:
                messages.error(request, str(exc))
            else:
                if signed_in and item.is_anonymous:
                    return _receipt_now(request, item)
                tracking.remember(request, item, {"ticket": item.ticket_no, "code": item.plain_access_code})
                return redirect("grievance:received")
    return render(request, "grievance/public_form.html", {"form": form, "categories": _categories(form), "days": services.RESPONSE_DAYS,
                                                          "signed_in": signed_in})


@never_cache
def received(request):
    """The receipt. The access code is shown ONCE: it is taken out of the session as the page is made, and only its hash is kept, so a refresh shows the ticket number alone.
    The receipt is kept for the idle time of `tracking` only; an old one is refused and cleared."""
    receipt = tracking.receipt_of(request)
    item = Grievance.objects.filter(pk=receipt["id"]).first() if receipt else None
    if item is None:
        return redirect("grievance:public")
    code = receipt.get("code", "")
    request.session[tracking.RECEIPT_KEY] = {**receipt, "code": ""}
    return render(request, "grievance/received.html", {"receipt": receipt, "code": code, "item": item, "kept_here": True,
                                                          "idle_minutes": tracking.IDLE_MINUTES})


def track(request):
    key, expired = tracking.tracked(request)
    item = Grievance.objects.filter(pk=key).first() if key else None
    form = TrackForm(request.POST if request.POST.get("action") == "find" else None, initial={"ticket": request.GET.get("ticket", "")})
    limited = False
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "find" and form.is_valid():
            if throttle.too_many(request, "grievance-track", limit=20):
                limited = True
            else:
                found = services.find(form.cleaned_data["ticket"], form.cleaned_data["code"])
                if found:
                    tracking.remember(request, found)
                    return redirect("grievance:track")
                form.add_error(None, "No grievance matches that number and code. Check both, exactly as they were shown to you.")
        elif action == "forget":
            tracking.forget(request)
            return redirect("grievance:track")
        elif item and action in ("reply", "reopen"):
            try:
                if action == "reopen":
                    services.reopen(item, request.POST.get("body", ""), None)
                    messages.success(request, "Reopened. The committee has your message.")
                else:
                    services.reply(item, request.POST.get("body", ""), None)
                    messages.success(request, "Sent. The committee sees it straight away.")
            except services.GrievanceProblem as exc:
                messages.error(request, str(exc))
            return redirect("grievance:track")
    thread = item.messages.filter(internal=False).select_related("author", "grievance") if item else []
    return render(request, "grievance/track.html", {"item": item, "form": form, "limited": limited, "thread": thread, "expired": expired,
                                                    "idle_minutes": tracking.IDLE_MINUTES, "progress": services.progress(item) if item else []})


# --- the person who raised it (portal) ------------------------------------------------------------

@portal_view(("student", "faculty", "office"))
def mine(request):
    rows = Grievance.objects.filter(submitted_by=request.user).annotate(
        replies=Count("messages", filter=Q(messages__internal=False) & ~Q(messages__author=request.user) & Q(messages__author__isnull=False)))
    return render(request, "grievance/mine.html", {"rows": rows, "days": services.RESPONSE_DAYS,
                                                   "handles": request.user.has_role(*services.HANDLERS)})


@portal_view(("student", "faculty", "office"))
def new(request):
    form = GrievanceForm(request.POST or None, request.FILES or None, signed_in=True)
    if request.method == "POST" and form.is_valid():
        try:
            item = _submit(request, form)
        except services.GrievanceProblem as exc:
            messages.error(request, str(exc))
        else:
            if item.is_anonymous:  # no account is stored with it, so the person keeps the ticket number and access code instead
                return _receipt_now(request, item)
            messages.success(request, f"Received as {item.ticket_no}. The committee answers within {services.RESPONSE_DAYS} working days.")
            return redirect("grievance:ticket", pk=item.pk)
    return render(request, "grievance/new.html", {"form": form, "categories": _categories(form), "days": services.RESPONSE_DAYS})


@portal_view(("student", "faculty", "office"))
def ticket(request, pk):
    item = get_object_or_404(Grievance.objects.select_related("submitted_by", "assigned_to", "attachment"), pk=pk)
    require(services.can_see(request.user, item), "This grievance is not yours to see.")
    handler = services.is_handler(request.user, item) and item.submitted_by_id != request.user.id
    acts = services.can_act(request.user, item)
    routes = services.can_route(request.user, item)
    own = item.submitted_by_id == request.user.id
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "reply" and (acts or own):
                services.reply(item, request.POST.get("body", ""), request.user, internal=acts and request.POST.get("internal") == "1")
                messages.success(request, "Note saved for the committee." if request.POST.get("internal") == "1" and acts else "Sent.")
            elif action == "take":
                services.assign(item, request.user)
                messages.success(request, "It is with you now.")
            elif action == "route":
                services.route(item, committee_member(request.POST.get("member")), request.user)
                messages.success(request, "Passed to the committee member. They have been told.")
            elif action == "resolve":
                services.resolve(item, request.user, request.POST.get("resolution", ""))
                messages.success(request, "Resolved. The person has been told what was done.")
            elif action == "reopen" and own:
                services.reopen(item, request.POST.get("body", ""), request.user)
                messages.success(request, "Reopened. The committee has your message.")
            elif action == "close" and item.status == "resolved":
                services.close(item, request.user)
                messages.success(request, "Closed.")
            else:
                raise PermissionDenied("You cannot do that on this grievance.")
        except services.GrievanceProblem as exc:
            messages.error(request, str(exc))
        return redirect("grievance:ticket", pk=item.pk)
    thread = item.messages.select_related("author", "grievance")
    if not services.can_read_notes(request.user, item):
        thread = thread.filter(internal=False)
    return render(request, "grievance/ticket.html", {
        "item": item, "thread": thread, "handler": handler, "acts": acts, "routes": routes, "own": own, "today": timezone.localdate(),
        "progress": services.progress(item), "members": services.committee_members() if routes else [],
        "reads_notes": services.can_read_notes(request.user, item),
        "back": reverse("grievance:queue") if handler else reverse("grievance:mine")})


def committee_member(pk):
    """The committee member chosen on the routing form, or None (the service then refuses it)."""
    return next((member for member in services.committee_members() if str(member.pk) == str(pk)), None)


# --- the committee --------------------------------------------------------------------------------

@portal_view(("faculty", "office"), roles=services.HANDLERS)
def queue(request):
    visible = services.visible_to(request.user)
    status, category, q = request.GET.get("status", "open"), request.GET.get("category", ""), request.GET.get("q", "").strip()
    rows = visible.select_related("assigned_to")
    today = timezone.localdate()
    if status == "open":
        rows = rows.filter(status__in=("open", "in_progress")).order_by("due_on", "created_at")
    elif status == "overdue":
        rows = rows.filter(status__in=("open", "in_progress"), due_on__lt=today).order_by("due_on")
    elif status in ("resolved", "closed"):
        rows = rows.filter(status=status).order_by("-updated_at")
    else:
        rows = rows.order_by("-created_at")
    if category:
        rows = rows.filter(category=category)
    if q:
        rows = rows.filter(Q(ticket_no__icontains=q) | Q(subject__icontains=q))
    if request.GET.get("mine"):
        rows = rows.filter(assigned_to=request.user)
    counts = dict(visible.filter(status__in=("open", "in_progress")).values_list("category").annotate(n=Count("id")))
    by_category = [{"label": label, "value": counts[key], "tone": Grievance.LOOKS[key][1]} for key, label in Grievance.CATEGORIES if counts.get(key)]
    page = Paginator(rows, 30).get_page(request.GET.get("page"))
    tabs = [("open", "Open"), ("resolved", "Resolved"), ("closed", "Closed"), ("all", "All")]
    categories = [(k, label) for k, label in Grievance.CATEGORIES if k not in Grievance.SENSITIVE or request.user.has_role(*services.SENSITIVE_HANDLERS)]
    context = {"page": page, "status": status, "category": category, "q": q, "mine": request.GET.get("mine"), "tabs": tabs,
               "categories": categories, "today": today, "sees_conduct": request.user.has_role(*services.SENSITIVE_HANDLERS),
               "days": services.RESPONSE_DAYS}
    if request.GET.get("partial"):
        return render(request, "grievance/partials/queue_rows.html", context)
    return render(request, "grievance/queue.html", {**context, "stats": services.queue_stats(visible), "by_category": by_category})


# --- research ethics ------------------------------------------------------------------------------

def _may_apply(user):
    return getattr(user, "faculty", None) is not None or getattr(user, "student", None) is not None


@portal_view(("student", "faculty"))
def ethics(request):
    rows = EthicsApplication.objects.filter(applicant=request.user).select_related("supervisor")
    faculty = getattr(request.user, "faculty", None)
    supervised = (EthicsApplication.objects.filter(supervisor=faculty).exclude(applicant=request.user).select_related("applicant")
                  if faculty else EthicsApplication.objects.none())
    return render(request, "grievance/ethics_mine.html", {"rows": rows, "supervised": supervised, "may_apply": _may_apply(request.user),
                                                          "reviewer": services.is_reviewer(request.user)})


def _default_supervisor(user):
    student = getattr(user, "student", None)
    scholar = getattr(student, "phd", None) if student else None
    if scholar is None:
        return None
    row = scholar.supervisions.filter(role="supervisor", faculty__isnull=False).select_related("faculty").first()
    return row.faculty if row else None


@portal_view(("student", "faculty"))
def ethics_new(request):
    require(_may_apply(request.user), "Only students and faculty of the department can apply.")
    form = EthicsForm(request.POST or None, request.FILES or None, initial={"supervisor": _default_supervisor(request.user)})
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            app = services.apply_for_ethics(request.user, data["title"], data["summary"], data["human"] == "yes", data["data_collection"],
                                            supervisor=data["supervisor"], uploads=form.uploads())
        except services.GrievanceProblem as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f"Sent to the ethics committee as {app.ref_no}.")
            return redirect("grievance:ethics_detail", pk=app.pk)
    return render(request, "grievance/ethics_new.html", {"form": form})


@portal_view(("student", "faculty", "office"))
def ethics_detail(request, pk):
    app = get_object_or_404(EthicsApplication.objects.select_related("applicant", "supervisor", "decided_by"), pk=pk)
    require(services.can_see_application(request.user, app), "This application is not yours to see.")
    reviewer = services.is_reviewer(request.user) and app.applicant_id != request.user.id
    can_review, can_decide = services.can_review(request.user, app), services.can_decide(request.user, app)
    own = app.applicant_id == request.user.id
    choices = [c for c in EthicsDecisionForm.DECISIONS if c[0] == "returned" or (can_decide and app.status == "in_review")]
    decision = EthicsDecisionForm(request.POST if request.POST.get("action") == "decide" else None, choices=choices)
    edit = EthicsForm(request.POST if request.POST.get("action") == "resubmit" else None, request.FILES or None, resubmit=True,
                      initial={"summary": app.summary, "data_collection": app.data_collection}) if own and app.status == "returned" else None
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "take" and app.status == "submitted":
                services.decide_ethics(app, request.user, "in_review")
                messages.success(request, "Marked as under review. The applicant and the Dean can see it.")
                return redirect("grievance:ethics_detail", pk=app.pk)
            if action == "decide" and decision.is_valid():
                services.decide_ethics(app, request.user, decision.cleaned_data["decision"], decision.cleaned_data["note"])
                messages.success(request, "Decision recorded. The applicant has been told.")
                return redirect("grievance:ethics_detail", pk=app.pk)
            if action == "resubmit" and edit is not None and edit.is_valid():
                services.resubmit(app, request.user, edit.cleaned_data["summary"], edit.cleaned_data["data_collection"], edit.uploads())
                messages.success(request, "Sent again. The committee has been told.")
                return redirect("grievance:ethics_detail", pk=app.pk)
        except services.GrievanceProblem as exc:
            messages.error(request, str(exc))
    steps = [("submitted", "Sent to the committee"), ("in_review", "Under review"), ("decided", "Decision")]
    reached = {"submitted": 1, "returned": 1, "in_review": 2, "approved": 3, "rejected": 3}.get(app.status, 1)
    return render(request, "grievance/ethics_detail.html", {
        "app": app, "reviewer": reviewer, "can_review": can_review, "can_decide": can_decide, "own": own, "decision": decision, "edit": edit,
        "steps": steps, "reached": reached, "documents": app.documents.all(),
        "back": reverse("grievance:ethics_queue") if reviewer else reverse("grievance:ethics"),
        "letters_url": _url("services:desk") if own and getattr(request.user, "student", None) is not None else ""})


def _url(name):
    """A link into another module, or "" if that module is not installed (modules talk loosely)."""
    try:
        return reverse(name)
    except NoReverseMatch:
        return ""


@portal_view(("faculty", "office"), roles=services.REVIEWERS + ("dean",))
def ethics_queue(request):
    status = request.GET.get("status", "waiting")
    rows = EthicsApplication.objects.select_related("applicant", "supervisor", "decided_by")
    if status == "waiting":
        rows = rows.filter(status__in=("submitted", "in_review"))
    elif status in ("returned", "approved", "rejected"):
        rows = rows.filter(status=status)
    year_start = timezone.localdate().replace(month=1, day=1)
    all_rows = EthicsApplication.objects.all()
    stats = {"waiting": all_rows.filter(status="submitted").count(), "review": all_rows.filter(status="in_review").count(),
             "returned": all_rows.filter(status="returned").count(),
             "cleared": all_rows.filter(status="approved", decided_at__date__gte=year_start).count()}
    tabs = [("waiting", "Waiting"), ("returned", "Sent back"), ("approved", "Cleared"), ("rejected", "Not cleared"), ("all", "All")]
    return render(request, "grievance/ethics_queue.html", {"rows": rows.order_by("created_at" if status == "waiting" else "-updated_at"),
                                                           "status": status, "stats": stats, "tabs": tabs})
