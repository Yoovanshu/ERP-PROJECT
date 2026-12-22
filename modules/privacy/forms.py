"""Forms for Privacy. The rules are checked again in the services; a form only helps the person fill the page in."""
from django import forms


class NomineeForm(forms.Form):
    name = forms.CharField(label="Nominee's full name", max_length=120)
    email = forms.EmailField(label="Nominee's email address")


class PublishNoticeForm(forms.Form):
    version = forms.CharField(label="Version name", max_length=40, help_text="For example 1.0. A name can be used only once.")
    title = forms.CharField(label="Title", max_length=160, initial="Privacy notice for FCB Digital Campus")
    body = forms.CharField(label="Text of the notice", widget=forms.Textarea(attrs={"rows": 18}),
                           help_text="Headings start with #, bullets with -, numbered steps with 1., tables use |, bold uses **, a link is the words in square brackets followed by the address in round brackets.")
    status = forms.ChoiceField(label="Has the university approved this text?", widget=forms.RadioSelect,
                               choices=[("approved", "Yes, the university approved it"), ("draft", "No, it is a draft")])


class DecisionForm(forms.Form):
    note = forms.CharField(label="Reply to the person", widget=forms.Textarea(attrs={"rows": 4}), max_length=2000,
                           help_text="The person reads this and it is kept with the request. Do not write their personal details in it.")


class GuardianForm(forms.Form):
    guardian_name = forms.CharField(label="Parent's or guardian's name", max_length=120, help_text="As it appears on the signed form. Do not copy their documents.")
