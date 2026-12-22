from django import forms
from django.core.files.uploadedfile import UploadedFile
from django.core.validators import URLValidator

from core.files import photo_max_mb, sanitised, upload_problem

from .models import Faculty, Staff, Student


class ImportForm(forms.Form):
    file = forms.FileField(help_text="CSV or Excel with columns: name, email, programme, batch, section, enrolment_no, exam_roll_no, phone, and date_of_birth (optional, like 2001-05-14).")
    send_invites = forms.BooleanField(required=False, initial=False, label="Ask for a sign-in link for each student (sent in the background)")

    def clean_file(self):
        upload = self.cleaned_data["file"]
        problem = upload_problem(upload, kinds=("sheet",), max_mb=10)
        if problem:
            raise forms.ValidationError(problem)
        return upload


class FacultyImportForm(ImportForm):
    """The faculty import: the same file checks, other columns."""

    file = forms.FileField(help_text="CSV or Excel with columns: email, first_name, last_name, designation (optional), title (optional).")
    send_invites = forms.BooleanField(required=False, initial=False, label="Ask for a sign-in link for each person (sent in the background)")


class StatusForm(forms.Form):
    status = forms.ChoiceField(choices=Student.STATUSES)
    reason = forms.CharField(max_length=255)


LOCKED_EMAIL_HELP = ("This person already has a sign-in account, so the email cannot be changed here. To change the email they sign in with, "
                     "ask for an email change: the person does it on My account, or you do it on their page in Settings, People and roles. "
                     "A Dean or the platform admin approves it, and this record follows when the new address confirms it.")


def lock_email_when_linked(form):
    """A record with a sign-in account keeps its email: the field is read-only, whatever the browser sends. Changing a sign-in email is a
    separate, guarded request (`core/email_change.py`), so the office cannot take over or relink a login by editing the email. When the
    request is confirmed, the record follows by itself (`services.follow_sign_in_email`, from the event `account.email_changed`)."""
    if form.instance and form.instance.pk and form.instance.user_id:
        form.fields["email"].disabled = True
        form.fields["email"].help_text = LOCKED_EMAIL_HELP


def read_only(form):
    """Show a form to someone who may read but not change it (the Dean): every field is disabled, so nothing they send is saved."""
    for field in form.fields.values():
        field.disabled = True


class FacultyForm(forms.ModelForm):
    areas_text = forms.CharField(required=False, label="Areas", help_text="Separate with commas.")

    class Meta:
        model = Faculty
        fields = ["title", "full_name", "designation", "role_note", "email", "on_leave_note", "orcid", "bio", "sort_order", "is_public"]
        widgets = {"bio": forms.Textarea(attrs={"rows": 5})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields["areas_text"].initial = ", ".join(self.instance.areas or [])
        lock_email_when_linked(self)

    def save(self, commit=True):
        self.instance.areas = [a.strip() for a in self.cleaned_data.get("areas_text", "").split(",") if a.strip()]
        return super().save(commit)


class MyProfileForm(forms.ModelForm):
    areas_text = forms.CharField(required=False, label="Areas", help_text="Separate with commas.")
    publications_text = forms.CharField(required=False, label="Selected publications", widget=forms.Textarea(attrs={"rows": 6}),
                                        help_text="One per line: Title | Journal or publisher | Year | Link (link optional).")

    class Meta:
        model = Faculty
        fields = ["bio", "orcid", "photo"]
        widgets = {"bio": forms.Textarea(attrs={"rows": 6})}
        labels = {"bio": "About you", "orcid": "ORCID iD"}

    def clean_photo(self):
        """A new public photo: checked like every upload, re-saved without hidden metadata, stored under a random name."""
        photo = self.cleaned_data.get("photo")
        if not isinstance(photo, UploadedFile):
            return photo  # no new file (kept or cleared)
        problem = upload_problem(photo, kinds=("photo",), max_mb=photo_max_mb())
        if problem:
            raise forms.ValidationError(problem)
        return sanitised(photo)

    def clean_publications_text(self):
        """Every link on a line must be a web address (http or https). A `javascript:` or `data:` link would run or show whatever its author wrote when a
        visitor clicks it on the public page, so the line is refused with its number."""
        text = self.cleaned_data.get("publications_text", "")
        for number, line in enumerate(text.splitlines(), start=1):
            link = (line.split("|")[3].strip() if line.count("|") >= 3 else "")
            if link:
                try:
                    URLValidator(schemes=["http", "https"])(link)
                except forms.ValidationError:
                    raise forms.ValidationError(f"Line {number}: the link must be a web address that starts with http:// or https://, for example https://doi.org/10.1000/xyz.") from None
        return text

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["areas_text"].initial = ", ".join(self.instance.areas or [])
        self.fields["publications_text"].initial = "\n".join(
            " | ".join(str(p.get(k, "")) for k in ("title", "venue", "year", "url")).rstrip(" |") for p in self.instance.publications or [])

    def save(self, commit=True):
        self.instance.areas = [a.strip() for a in self.cleaned_data.get("areas_text", "").split(",") if a.strip()]
        pubs = []
        for line in self.cleaned_data.get("publications_text", "").splitlines():
            parts = [p.strip() for p in line.split("|")]
            if parts and parts[0]:
                parts += [""] * (4 - len(parts))
                pubs.append({"title": parts[0], "venue": parts[1], "year": parts[2], "url": parts[3]})
        self.instance.publications = pubs
        return super().save(commit)


class StaffForm(forms.ModelForm):
    class Meta:
        model = Staff
        fields = ["title", "full_name", "designation", "employment", "email", "sort_order", "is_public"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        lock_email_when_linked(self)
