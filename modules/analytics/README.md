# Reports

One page with every queue and number the office cares about, and every table as an Excel download.
It imports no other feature. Each module declares its own numbers, and this page shows whatever is switched on.

## Who does what

| Person | What they can do |
|---|---|
| Office staff | All numbers and tables, with Excel downloads |
| The Dean | The same on screen, a programme comparison, and downloads of tables that name nobody |
| Programme coordinator | The summary for their own programmes, without names |

The full rule for every role is in the [permission matrix](../../docs/security/permission-matrix.md).

## How it works

- **Modules plug in through three hooks:** `kpis()` for numbers, `reports()` for tables and `programme_facts()` for the Dean's comparison.
- **"Needs attention"** collects every number a module marked as an alert, such as overdue requests. Each one links to its queue.
- **A table says who may read it** and whether it names people. That decides who can download it. Every download is in the audit log.
- **One broken module does not break the page.** Its error is logged and the rest still loads.

```python
def kpis(self, request):
    return [Kpi("Fees", "Proofs to check", 22, "Payment proofs waiting", "sky", "/portal/fees/", alert=True)]
```

## Where to look

| File | What is in it |
|---|---|
| `services.py` | Collects the numbers and decides who may download |
| `views.py` | The dashboard, one table, the programme comparison |

**Builds on:** [core](../../core/README.md), [academics](../academics/README.md), [people](../people/README.md).

**Events:** None.

**Demo data:** None of its own. The numbers come from the other modules.

**Tests:** `python -m pytest modules/analytics`
