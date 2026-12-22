"""Exam sessions replace the free-text session label; schedules get a label and reminder time;
records remember when proof was sent. ExamRegistration was unused, so it is rebuilt."""
import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("academics", "0002_initial"),
        ("fees", "0001_initial"),
        ("people", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.DeleteModel(name="ExamRegistration"),
        migrations.AddField(
            model_name="feeschedule", name="label",
            field=models.CharField(blank=True, help_text='What students see, e.g. "Semester III fee".', max_length=120),
        ),
        migrations.AddField(model_name="feeschedule", name="published_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="feeschedule", name="last_reminded_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AlterField(
            model_name="feeschedule", name="batch",
            field=models.ForeignKey(blank=True, help_text="Leave empty for every batch of the programme.", null=True,
                                    on_delete=django.db.models.deletion.CASCADE, related_name="fee_schedules", to="academics.batch"),
        ),
        migrations.AlterField(
            model_name="feeschedule", name="payment_url",
            field=models.URLField(blank=True, help_text="Where students pay (the University's portal)."),
        ),
        migrations.AlterModelOptions(name="feeschedule", options={"ordering": ["due_on", "programme__order"]}),
        migrations.AddField(model_name="feerecord", name="submitted_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddIndex(model_name="feerecord", index=models.Index(fields=["status"], name="fees_feerec_status_8e9c02_idx")),
        migrations.CreateModel(
            name="ExamSession",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("label", models.CharField(help_text='e.g. "November-December 2026".', max_length=80)),
                ("form_due_on", models.DateField(blank=True, help_text="Last date for the examination form.", null=True)),
                ("portal_url", models.URLField(blank=True, help_text="The University examination portal or its notice.")),
                ("is_open", models.BooleanField(default=True)),
                ("programmes", models.ManyToManyField(blank=True, help_text="Leave empty for every programme.", to="academics.programme")),
                ("term", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="exam_sessions", to="academics.term")),
            ],
            options={"ordering": ["-term__starts_on", "label"]},
        ),
        migrations.CreateModel(
            name="ExamRegistration",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("form_submitted", models.BooleanField(default=False)),
                ("form_submitted_at", models.DateTimeField(blank=True, null=True)),
                ("admit_card_received", models.BooleanField(default=False)),
                ("note", models.CharField(blank=True, max_length=200)),
                ("session", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="registrations", to="fees.examsession")),
                ("student", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="exam_registrations", to="people.student")),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+",
                                                 to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["student__full_name"], "unique_together": {("session", "student")}},
        ),
    ]
