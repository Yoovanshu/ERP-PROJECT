"""The application-level guard of the audit log: what `AuditEvent.objects` refuses.

The audit log is append only. `AuditEvent.save` refuses to update a row and `AuditEvent.delete` refuses to delete one; this queryset
does the same for the bulk forms. On PostgreSQL a database trigger (migration 0004) refuses the same things from any other
program, and SQLite (the laptop demo) has only this guard. Rows are added one at a time through `core.audit.log`, which chains each
one to the one before it (core/audit_hash.py), so `bulk_create` is refused as well: it would write rows with no chain.
"""
from django.db import models


class AuditLogError(Exception):
    """Raised when something tries to change, replace or delete an audit event."""


class AuditQuerySet(models.QuerySet):
    """Lets the audit log be read and added to, never changed in bulk."""

    def _refuse(self, what):
        raise AuditLogError(f"The audit log cannot be {what}. Entries are only ever added, through core.audit.log.")

    def update(self, **kwargs):
        self._refuse("changed")

    def bulk_update(self, objs, fields, batch_size=None):
        self._refuse("changed")

    def delete(self):
        self._refuse("deleted")

    def bulk_create(self, objs, *args, **kwargs):
        self._refuse("filled in bulk")
