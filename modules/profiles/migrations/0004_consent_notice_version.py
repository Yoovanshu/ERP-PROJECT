"""Records which version of the privacy notice a student saw when they gave their profile consent, corrects the seeded consent text, and puts the date of birth on the student record.

1. `FormResponse.consent_notice_version` is added. Every consent given before notices had versions gets "before-notice"; its date stays as it was.
2. The consent text seeded into the three default profile forms said uploaded documents are deleted when no longer needed. The system anonymises and keeps records,
   so that sentence was not true. A form that still carries EXACTLY the old seeded text gets the corrected text. A form
   the office edited is left alone.
3. The student record is the single source of a date of birth. For each verified profile whose student has none on the record, the verified answer is copied
   onto the record (a plausible date only). The profile answer itself is left as it is.
Reversing does nothing: nothing here can be undone without losing what was recorded.
"""
import datetime

from django.db import migrations, models

OLD_TEXT = """Why we ask. The department uses your profile to issue certificates, your ID card and library card, to reach your family in an emergency, and to send the University the returns it asks for.

What we collect. Only the questions below. Each question says which process uses it.

Who sees it. The department office, and the coordinator of your programme. Restricted answers (category, disability, Aadhaar and bank details) are encrypted; only named office staff can open them, and every time they do it is recorded with their name.

How long we keep it. While you study here, and afterwards only as long as the University's rules on alumni records require. Uploaded documents are deleted when they are no longer needed.

Your rights. You can see everything you have given here at any time, ask the office for a copy, and ask for corrections. This follows India's Digital Personal Data Protection Act, 2023."""
NEW_TEXT = """Why we ask. The department uses your profile to issue certificates, your ID card and library card, to reach you and your family in an emergency, and to send the University the returns it asks for. Each question tells you what it is used for.

What is optional. Questions marked optional can be left blank. Restricted questions (category, disability support, Aadhaar last four digits, bank details) are encrypted. Only office staff can open them, with a written reason each time.

How long. While you study here and for 1 year after, unless a rule says longer. Your academic record is kept for good.

Your rights. You can see, correct, download and ask to erase your data in My data, and complain to the data protection contact. The full notice is in My data and on the sign-in page."""


def apply(apps, schema_editor):
    FormResponse = apps.get_model("profiles", "FormResponse")
    FormSchema = apps.get_model("profiles", "FormSchema")
    Student = apps.get_model("people", "Student")
    FormResponse.objects.filter(consent_given_at__isnull=False, consent_notice_version="").update(consent_notice_version="before-notice")
    FormSchema.objects.filter(consent_text=OLD_TEXT).update(consent_text=NEW_TEXT)
    today = datetime.date.today()
    for response in FormResponse.objects.filter(status="verified", student__date_of_birth__isnull=True).select_related("student"):
        try:
            day = datetime.date.fromisoformat(str((response.data or {}).get("date_of_birth")))
        except ValueError:
            continue
        if today.replace(year=today.year - 100, day=min(today.day, 28)) <= day <= today:
            Student.objects.filter(pk=response.student_id, date_of_birth__isnull=True).update(date_of_birth=day)


class Migration(migrations.Migration):

    dependencies = [
        ("profiles", "0003_encrypt_restricted_change_values"),
        ("people", "0002_import_run"),
    ]

    operations = [
        migrations.AddField(
            model_name="formresponse",
            name="consent_notice_version",
            field=models.CharField(
                blank=True, max_length=40,
                help_text="The version of the privacy notice that was current when the student pressed the consent button. \"before-notice\" for a consent given before notices had versions."),
        ),
        migrations.RunPython(apply, migrations.RunPython.noop),
    ]
