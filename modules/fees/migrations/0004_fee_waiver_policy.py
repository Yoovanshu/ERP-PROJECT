"""The approval chain for fee waivers: one step, the Dean decides.

Office staff ask for a waiver; the engine refuses the person who asked as its decider. The chain is data: the Dean can read and
change it in Settings, Approval chains. Running this twice changes nothing, and a step the Dean already edited is never overwritten.
"""
from django.db import migrations


def create_policy(apps, schema_editor):
    Policy = apps.get_model("core", "ApprovalPolicy")
    Step = apps.get_model("core", "ApprovalStep")
    policy, _ = Policy.objects.get_or_create(
        key="fee-waiver",
        defaults={"name": "Fee waiver", "description": "Office staff ask; the Dean decides whether a student's fee is waived."},
    )
    if not Step.objects.filter(policy=policy).exists():
        Step.objects.create(policy=policy, order=1, label="Dean", role_id="dean", scope="any")


class Migration(migrations.Migration):
    dependencies = [("core", "0002_roles"), ("fees", "0003_fee_waivers")]
    operations = [migrations.RunPython(create_policy, migrations.RunPython.noop)]
