"""Notices: the public list and pages, the portal inbox, writing a notice, and delivery statistics."""
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core import audit
from core.permissions import is_office, portal_view, require

from . import services
from .forms import ComposeForm
from .models import Notice, NoticeReceipt


def _live():
    now = timezone.now()
    return Q(publish_at__lte=now) & (Q(expire_at__isnull=True) | Q(expire_at__gt=now))


# --- public ------------------------------------------------------------------------------------

def public_list(request):
    rows = Notice.objects.filter(_live(), is_public=True)
    category, q = request.GET.get("category", ""), request.GET.get("q", "").strip()
    if category:
        rows = rows.filter(category=category)
    if q:
        rows = rows.filter(Q(title__icontains=q) | Q(summary__icontains=q))
    used = dict(Notice.objects.filter(_live(), is_public=True).values_list("category").annotate(n=Count("id")))
    page = Paginator(rows.order_by("-pinned", "-publish_at"), 20).get_page(request.GET.get("page"))
    return render(request, "notices/public_list.html", {"page": page, "category": category, "q": q,
                                                        "categories": [(k, label, used[k]) for k, label in Notice.CATEGORIES if k in used]})


def public_detail(request, slug):
    notice = get_object_or_404(Notice, slug=slug)
    if not notice.is_public or not notice.is_live:
        raise Http404("No such notice")
    more = Notice.objects.filter(_live(), is_public=True, category=notice.category).exclude(pk=notice.pk)[:4]
    return render(request, "notices/public_detail.html", {"notice": notice, "more": more})


# --- portal -------------------------------------------------------------------------------------

@portal_view(("student", "faculty", "office"))
def inbox(request):
    rows = list(services.inbox(request.user)[:80])
    receipts = {r.notice_id: r for r in NoticeReceipt.objects.filter(user=request.user, notice__in=rows)}
    for n in rows:
        n.receipt = receipts.get(n.pk)
        n.unread = bool(n.receipt and not n.receipt.read_at)
    show = request.GET.get("show", "")
    if show == "unread":
        rows = [n for n in rows if n.receipt and not n.receipt.read_at]
    elif show == "confirm":
        rows = [n for n in rows if n.requires_ack and not (n.receipt and n.receipt.acknowledged_at)]
    return render(request, "notices/inbox.html", {"rows": rows, "show": show, "can_write": services.can_send(request.user)})


@portal_view(("student", "faculty", "office"))
def read(request, slug):
    notice = get_object_or_404(Notice, slug=slug)
    mine = notice.receipts.filter(user=request.user).exists()
    require(mine or (notice.is_public and notice.is_live) or is_office(request.user), "This notice was not sent to you.")
    if request.method == "POST" and request.POST.get("action") == "ack":
        try:
            services.acknowledge(notice, request.user)
            messages.success(request, "Thank you. The office can see you have read it.")
        except services.NoticeProblem as exc:
            messages.error(request, str(exc))
        return redirect("notices:read", slug=slug)
    receipt = services.mark_read(notice, request.user) if mine else None
    return render(request, "notices/read.html", {"notice": notice, "receipt": receipt})


@portal_view(("faculty", "office"))
def compose(request):
    scope = services.sending_scope(request.user)
    office, groups = scope["office"], scope["groups"]
    require(services.can_send(request.user), "Only the office, teachers and programme coordinators can send notices.")
    form = ComposeForm(request.POST or None, groups=groups, office=office, programmes=scope["programmes"])
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        notice = Notice.objects.create(
            title=data["title"], category=data["category"], summary=data["summary"], body=services.plain_to_html(data["body"]),
            is_public=bool(data.get("is_public")), audience=form.audience(), pinned=bool(data.get("pinned")),
            requires_ack=data["requires_ack"], link_url=data["link_url"], link_label=data["link_label"],
            publish_at=data["publish_at"] or timezone.now(), expire_at=data["expire_at"], author=request.user)
        audit.log("create", notice, summary=f"Notice written: {notice}", actor=request.user)
        count = services.deliver(notice, request.user)
        messages.success(request, f"Sent to {count} people." if notice.delivered_at else "Scheduled. It goes out at the time you chose.")
        return redirect("notices:stats", slug=notice.slug) if office else redirect("notices:inbox")
    return render(request, "notices/compose.html", {"form": form, "office": office})


@portal_view("office")
def manage(request):
    rows = (Notice.objects.annotate(reach=Count("receipts"), read=Count("receipts", filter=Q(receipts__read_at__isnull=False)),
                                    acked=Count("receipts", filter=Q(receipts__acknowledged_at__isnull=False)))
            .select_related("author").order_by("-publish_at"))
    page = Paginator(rows, 30).get_page(request.GET.get("page"))
    for n in page:
        n.who = services.describe(n.audience, n.is_public)
    return render(request, "notices/manage.html", {"page": page})


@portal_view("office")
def stats(request, slug):
    notice = get_object_or_404(Notice, slug=slug)
    if request.method == "POST" and request.POST.get("action") == "remind":
        messages.success(request, f"Reminder sent to {services.remind_unacknowledged(notice, request.user)} people.")
        return redirect("notices:stats", slug=slug)
    receipts = notice.receipts.select_related("user")
    waiting = [r for r in receipts if (notice.requires_ack and not r.acknowledged_at) or (not notice.requires_ack and not r.read_at)]
    total = receipts.count()
    return render(request, "notices/stats.html", {
        "notice": notice, "total": total, "read": receipts.filter(read_at__isnull=False).count(),
        "acked": receipts.filter(acknowledged_at__isnull=False).count(), "waiting": waiting[:120], "who": services.describe(notice.audience, notice.is_public)})
