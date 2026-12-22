"""The approval chain for the award of a PhD: one step, the Dean approves.

The PhD coordinator records that the viva was held (and is never the scholar's supervisor); the Dean approves; only then does the
scholar's stage become "awarded". The engine refuses the person who recorded it, the scholar and the supervisors as the Dean's
decider. The chain is data: the Dean can read and change it in Settings, Approval chains. Running this twice changes nothing, and a
step the Dean already edited is never overwritten.
"""
from django.db import migrations


def create_policy(apps, schema_editor):
    Policy = apps.get_model("core", "ApprovalPolicy")
    Step = apps.get_model("core", "ApprovalStep")
    policy, _ = Policy.objects.get_or_create(
        key="phd-award",
        defaults={"name": "Award of a PhD", "description": "The PhD coordinator records the viva; the Dean approves the award."},
    )
    if not Step.objects.filter(policy=policy).exists():
        Step.objects.create(policy=policy, order=1, label="Dean", role_id="dean", scope="any")


class Migration(migrations.Migration):
    dependencies = [("core", "0002_roles"), ("phd", "0003_phd_award")]
    operations = [migrations.RunPython(create_policy, migrations.RunPython.noop)]
