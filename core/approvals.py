"""The approval engine shared by documents, hall bookings and leave requests.

A request model opts in by inheriting ApprovableMixin and filling three hooks:

    class BookingRequest(ApprovableMixin, UUIDModel):
        def approval_scope(self):          # which programme / body / hall this concerns
            return {"student_body": self.body_id, "venue": self.venue_id}
        def on_final_approval(self, actor): ...
        def on_rejected(self, actor, comment): ...

Then views call the functions below:

    approvals.start(request_obj, policy_key="student-event")   # raises NoApprovalChain if the chain is missing or has no steps
    approvals.can_act(user, request_obj)          -> bool
    approvals.decide(user, request_obj, "approve", "Looks good")
    approvals.waiting_for(user, BookingRequest.objects.filter(status="pending"))

Four rules the engine keeps for every request (docs/security/permission-matrix.md):
- a request that is not waiting cannot be decided: `can_act` is False and `decide` refuses once the status is anything but a waiting one
  (decided, rejected, sent back, cancelled), and `decide` re-reads the row under a lock first, so two decisions at once cannot both count;
- nobody approves their own request: `can_act` is False for every person `approval_parties()` names;
- nobody bypasses a step: a Django superuser must hold the step's role like anyone else;
- a chain with no steps never approves by itself: `start` refuses it (`NoApprovalChain`), and the caller shows the message and
  keeps the request from being made. A kind of request that is meant to be issued with no human step says so on its own
  (the Service Desk's "issue at once" switch, which only the Dean changes); it does not rely on an empty chain.
"""
from django.core.exceptions import PermissionDenied
from django.db import models, transaction

from . import audit, roles
from .models import ApprovalAction, ApprovalPolicy

# Where a request keeps the person who made it (and the student it is about). A dotted name is followed through related rows.
# A model with its requester in another field overrides `approval_parties`.
PARTY_FIELDS = ("requested_by", "created_by", "submitted_by", "requester", "user", "applicant", "student.user", "scholar.student.user")
# Statuses of a request that is waiting for a decision (the same list the progress tracker uses).
WAITING_STATUSES = ("pending", "held", "submitted", "in_review")


class NoApprovalChain(Exception):
    """The approval chain for a request is missing or has no steps, so nobody could ever decide it. The request must not go ahead
    (and certainly must not approve itself). The message is written for the person who sees it."""


class ApprovableMixin(models.Model):
    """Adds an approval chain to a request table."""

    approval_policy = models.ForeignKey(
        "core.ApprovalPolicy", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    current_step = models.PositiveSmallIntegerField(default=1)

    class Meta:
        abstract = True

    # --- hooks a request model fills in ---------------------------------------
    def approval_scope(self):
        """Ids used by scoped steps: {"programme": id, "student_body": id, "venue": id}."""
        return {}

    def on_final_approval(self, actor):
        """Called once the last step approves. Save your own status here."""

    def on_rejected(self, actor, comment):
        """Called when any step rejects."""

    def on_returned(self, actor, comment):
        """Called when a step sends the request back to the requester for changes."""

    def approval_parties(self):
        """The ids of the users who are party to this request: they may never decide a step of it.

        The default reads the fields named in `PARTY_FIELDS` when the model has them (the person who requested it, and the student
        it is about). Override it when the requester is kept somewhere else. Returns a set of user ids, possibly empty.
        """
        found = set()
        for path in PARTY_FIELDS:
            *walk, last = path.split(".")
            row = self
            for name in walk:
                row = getattr(row, name, None)
                if row is None:
                    break
            if row is not None and getattr(row, f"{last}_id", None) is not None:
                found.add(getattr(row, f"{last}_id"))
        return found

    # --- helpers ----------------------------------------------------------------
    def approval_steps(self):
        if not self.approval_policy_id:
            return []
        return list(self.approval_policy.steps.select_related("role").order_by("order"))

    def current_step_def(self):
        for step in self.approval_steps():
            if step.order == self.current_step:
                return step
        return None

    def approval_history(self):
        return ApprovalAction.objects.filter(object_type=self._meta.label, object_id=str(self.pk)).select_related("actor")

    def approval_progress(self):
        """Rows for a progress tracker: [{label, state: done|current|todo|rejected, action}]."""
        history = {a.step_order: a for a in self.approval_history()}  # latest decision per step wins
        waiting = getattr(self, "status", "") in ("pending", "held", "submitted", "in_review")
        rows = []
        for step in self.approval_steps():
            action = history.get(step.order)
            if action and action.decision == "approve" and (step.order < self.current_step or not waiting):
                state = "done"
            elif action and action.decision == "reject":
                state = "rejected"
            elif step.order == self.current_step and getattr(self, "status", "") in ("pending", "held", "submitted", "in_review"):
                state = "current"
            elif step.order < self.current_step:
                state = "done"
            else:
                state = "todo"
            rows.append({"label": step.label, "state": state, "action": action})
        return rows


def start(obj, policy_key=None, policy=None):
    """Attach a policy and put the request on step 1. Nothing is saved.

    Inputs: the request, and the policy itself or its key.
    Errors: `NoApprovalChain` when the policy is missing (an unknown key, or none given) or has no steps. It fails closed: a chain
    with nothing in it never approves a request. The request is left untouched, so the caller can refuse it with the message.
    """
    if policy is None and policy_key:
        policy = ApprovalPolicy.objects.filter(key=policy_key).first()
    if policy is None or not policy.steps.exists():
        raise NoApprovalChain("The approval chain for this request is not set up, so it cannot be sent yet. "
                              "The Dean can add its steps in Settings, Approval chains.")
    obj.approval_policy = policy
    obj.current_step = 1


def is_waiting(obj):
    """True while the request is waiting for a decision. A model with no `status` field is always waiting."""
    status = getattr(obj, "status", None)
    return status is None or status in WAITING_STATUSES


def can_act(user, obj):
    """True if `user` may decide the request's current step.

    The request must still be waiting (a decided, rejected, sent back or cancelled one cannot be decided again), the person must hold the step's role today (a Django superuser holds only `super_admin`, so there is no bypass), the role's
    scope must cover the request, and the person must not be party to the request (`approval_parties`).
    """
    if not user.is_authenticated:
        return False
    if not is_waiting(obj):
        return False
    step = obj.current_step_def()
    if step is None:
        return False
    if user.id in obj.approval_parties():
        return False
    if not user.has_role(step.role_id):
        return False
    if step.scope == "any":
        return True
    wanted = obj.approval_scope().get(step.scope)
    return wanted is not None and str(wanted) in user.scope_ids(step.role_id, step.scope)


def waiting_for(user, queryset):
    """Requests in `queryset` whose current step this person can decide."""
    return [obj for obj in queryset if can_act(user, obj)]


@transaction.atomic
def decide(user, obj, decision, comment=""):
    """Record a decision on the current step and move the request along.

    decision: "approve", "reject" or "return". Rejecting or returning needs a comment.
    The request is re-read under a row lock first, so a decision made a moment ago on another copy of it (a double click, a second
    tab, two people at once) is seen: the second one is refused, not recorded on top of the first.
    Raises PermissionDenied if the request is no longer waiting, or the person cannot act on this step.
    Returns "approved" (chain finished), "next" (moved to the next step), "rejected" or "returned".
    """
    if decision not in {"approve", "reject", "return"}:
        raise ValueError("Unknown decision")
    obj.refresh_from_db(from_queryset=type(obj)._base_manager.select_for_update())
    if not is_waiting(obj):
        raise PermissionDenied("This request has already been decided, so nothing was changed.")
    if not can_act(user, obj):
        raise PermissionDenied("This request is not waiting for you.")
    if decision in {"reject", "return"} and not comment.strip():
        raise ValueError("Add a short reason so the requester knows what to do.")
    step = obj.current_step_def()
    ApprovalAction.objects.create(
        object_type=obj._meta.label, object_id=str(obj.pk), step_order=step.order,
        step_label=step.label, actor=user, decision=decision, comment=comment.strip(),
    )
    audit.log({"approve": "approve", "reject": "reject", "return": "update"}[decision], obj,
              summary=f"{step.label}: {decision} {obj}", actor=user)
    if decision == "reject":
        obj.on_rejected(user, comment)
        return "rejected"
    if decision == "return":
        obj.on_returned(user, comment)
        return "returned"
    later = [s for s in obj.approval_steps() if s.order > step.order]
    if later:
        obj.current_step = later[0].order
        obj.save(update_fields=["current_step"])
        return "next"
    obj.on_final_approval(user)
    return "approved"


def approvers_for_current_step(obj):
    """The people to notify that a request is waiting: active holders of the step's role today (and of its scope), without
    anyone who is party to the request. A role that has ended, or not started yet, is not told."""
    step = obj.current_step_def()
    if step is None:
        return []
    scope_type = scope_id = None
    if step.scope != "any":
        scope_id = obj.approval_scope().get(step.scope)
        if scope_id is None:
            return []
        scope_type = step.scope
    parties = obj.approval_parties()
    return [u for u in roles.holders(step.role_id, scope_type, scope_id) if u.id not in parties]


def requests_waiting_at(step):
    """How many requests are waiting for a decision at this step of a chain, across every kind of request.

    Used before a step is removed from a chain (core/views_settings.py): a step with requests waiting at it is not removed.
    """
    from django.apps import apps

    total = 0
    for model in apps.get_models():
        if not issubclass(model, ApprovableMixin):
            continue
        rows = model.objects.filter(approval_policy_id=step.policy_id, current_step=step.order)
        if any(f.name == "status" for f in model._meta.fields):
            rows = rows.filter(status__in=WAITING_STATUSES)
        total += rows.count()
    return total


def decide_from_post(request, obj):
    """Read decision and comment from a POST (the shared approval buttons) and decide.
    Returns (result, error_message)."""
    decision = request.POST.get("decision") or "approve"
    comment = request.POST.get("comment", "")
    try:
        return decide(request.user, obj, decision, comment), None
    except (ValueError, PermissionDenied) as exc:
        return None, str(exc)


RESULT_WORDS = {"approved": "Approved", "next": "Approved. Sent to the next step", "rejected": "Rejected", "returned": "Sent back"}
