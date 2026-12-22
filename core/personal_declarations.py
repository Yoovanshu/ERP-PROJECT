"""The personal data held by core itself: accounts, notifications, private uploads, sign-in security records, role history.

`CoreModule.personal_data()` returns `DECLARATIONS`; `CoreModule.personal_data_exempt()` returns `EXEMPT`. The audit log is NOT declared: it is
append only by design and kept to meet legal duties (see `EXEMPT`).
"""
from .modules import PersonalData, keep, placeholder

SIGN_IN_PEOPLE = "The person (My account). Office staff, the Dean and the platform admin see name and email in People and roles."
ONLY_THE_PERSON = "Only the person."
SECURITY = "Hidden: only a salted hash or a public key is stored. Nobody can read a secret from it."
REQUESTS = "The person, the Dean and the platform admin (Account requests)."

DECLARATIONS = [
    PersonalData("core.User", ["first_name", "last_name"], "identity", "Say who is signed in and who a record belongs to.", SIGN_IN_PEOPLE,
                 "contact_details", "pk", {"first_name": placeholder("Former user"), "last_name": "blank"}, clock="date_joined"),
    PersonalData("core.User", ["email", "phone"], "contact", "Sign in, send sign-in links and messages.",
                 SIGN_IN_PEOPLE, "contact_details", "pk", {"email": "hash", "phone": "blank"}, clock="date_joined",
                 note="The sign-in email becomes a stand-in address that no mail can reach."),
    PersonalData("core.User", ["password", "two_step_secret", "last_login"], "account", "Keep the account safe.",
                 "Hidden: the password is a one-way hash and the two-step secret is never shown.", "account_security", "pk",
                 {"password": placeholder("!anonymised"), "two_step_secret": "blank", "last_login": "null"}, clock="date_joined",
                 note="The password becomes a value no password can match."),
    PersonalData("core.Notification", ["title", "body", "link"], "communication", "Tell the person what needs their attention.", ONLY_THE_PERSON,
                 "notifications", "user", {"title": "scrub", "body": "scrub", "link": "blank"}),
    PersonalData("core.OutgoingEmail", ["to_address", "subject", "body", "html", "last_error"], "communication",
                 "Send the person the email the site wrote for them, and keep the record that it went out.",
                 "Nobody in the portal: only the server team can read the table.", "notifications", "user",
                 {"to_address": "hash", "subject": "scrub", "body": "scrub", "html": "scrub", "last_error": "blank"},
                 note="The address, the subject and the words of every email sent to the person (sign-in links, security notices, copies of notifications). "
                      "A sent row is kept as the record that it went out; the retention review lists old ones. A message still waiting when the person is "
                      "anonymised is not sent (nobody can receive it). A reset or sign-in link inside an old body has already expired."),
    PersonalData("core.StoredFile", ["original_name", "file"], "media", "Hold what the person uploaded: receipts, scans, photos, letters.",
                 "The person. Others only as the rule for each kind of file says.", "academic_record", "owner",
                 {"original_name": "filename", "file": "blank"},
                 note="The file moves to the sealed folder and is never served. To confirm by the university's lawyer: whether sealed files must be "
                      "kept, handed over or destroyed. The file row does not know what it belongs to, so the longest retention rule applies."),
    PersonalData("core.RecoveryCode", ["code_hash"], "account", "Let the person in when the phone is lost.", SECURITY, "account_security", "user",
                 {"code_hash": "blank"}),
    PersonalData("core.Passkey", ["credential_id", "public_key", "user_handle", "name", "transports"], "account", "Let the person sign in with a passkey.",
                 SECURITY, "account_security", "user",
                 {"credential_id": "hash", "public_key": "blank", "user_handle": "hash", "name": placeholder("Removed passkey"), "transports": "blank"}),
    PersonalData("core.TwoStepReset", ["reason", "decision_note"], "account", "Record why a two-step sign-in was reset and who decided.", REQUESTS,
                 "account_security", "user", {"reason": "scrub", "decision_note": "scrub"}),
    PersonalData("core.EmailChange", ["old_email", "new_email", "reason", "decision_note"], "account", "Record a change of sign-in email and who decided.",
                 REQUESTS, "account_security", "user",
                 {"old_email": "hash", "new_email": "hash", "reason": "scrub", "decision_note": "scrub"}),
    PersonalData("core.Invitation", ["last_error"], "communication", "Send the person their sign-in link and remember if it failed.",
                 "Office staff, the Dean and the platform admin (People and roles).", "invitations", "user", {"last_error": "blank"},
                 note="The error text can hold the email address the link was sent to."),
    PersonalData("core.Offboarding", ["reason", "note"], "account", "Record that the person has left and why.",
                 "Office staff, the Dean and the platform admin (Leavers).", "account_security", "user",
                 {"reason": "scrub", "note": "scrub"},
                 note="Anonymising writes the same sentence as the reason when it switches an account off, so running it twice changes nothing."),
    PersonalData("core.ApprovalAction", ["comment"], "communication", "Record what an approver wrote when deciding a request.",
                 "The people who act on that kind of request; the person sees comments on their own requests.", "operational_requests", "actor",
                 {"comment": "scrub"}, clock="at",
                 note="Comments approvers wrote on the person's OWN requests (leave, fee waiver, service request, hall booking, PhD award) are scrubbed too; "
                      "the decision, the step and the date stay."),
    PersonalData("core.RoleAssignment", ["role", "scope_type", "scope_id", "valid_from", "valid_until"], "account",
                 "Record which jobs the person held and when, so it is clear who could do what.",
                 "Office staff, the Dean and the platform admin (People and roles).", "account_security", "user",
                 {name: keep("Role history is kept for accountability: it shows who could do what, and when.")
                  for name in ["role", "scope_type", "scope_id", "valid_from", "valid_until"]}),
]

AUDIT_REASON = ("The audit log is append only by design and cannot be changed by anyone, the platform admin included. It is kept to meet "
                "legal duties and to show who did what. Its summaries name accounts, and the sign-in email change flow masks addresses. "
                "To confirm by the university's lawyer: the audit log is kept as it is under the legitimate use of complying with law "
                "(DPDP Act 2023, section 7), and for how long.")
EXEMPT = {
    "core.AuditEvent": AUDIT_REASON,
    "core.TwoStepReset.requested_by": "Who asked for the reset is kept for accountability (two people must act).",
    "core.TwoStepReset.decided_by": "Who decided the reset is kept for accountability (two people must act).",
    "core.EmailChange.requested_by": "Who asked for the change is kept for accountability (two people must act).",
    "core.EmailChange.decided_by": "Who decided the change is kept for accountability (two people must act).",
    "core.Invitation.requested_by": "Who sent the invitation is kept for accountability.",
    "core.Offboarding.by": "Who switched the account off is kept for accountability.",
    "core.RetentionReview": "A list of account numbers and counts for the data protection officer. It holds no names, and the officer who decided it is kept "
                            "for accountability.",
    "core.JobLease": "Not personal: which jobs container holds the right to run the scheduled jobs (a host name and a process number).",
    "core.Role.name": "Not personal: the name of a job such as Dean.",
    "core.ApprovalPolicy.name": "Not personal: the name of an approval chain.",
}
