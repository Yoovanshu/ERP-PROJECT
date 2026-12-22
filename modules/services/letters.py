"""How the wording office staff type becomes the body of a letter, safely.

The wording lives in `DocumentTemplate.html` and `.css`, edited in Settings. Anyone who can edit it controls what the
server prints into a PDF, so three guards stand between the editor and the server:

1. A closed template engine (`LETTER_ENGINE`): the plain Django tags and filters only. No `include`, `extends` or `load`,
   so a letter cannot pull in another template or a tag library.
2. Plain values only: a letter sees strings, numbers, dates and small dictionaries of those (`plain`, `Record`), never a
   student or request object, so it cannot walk from `student` to a password hash or another table.
3. Refused markup (`template_problems`, `css_problems`): script, frames, outside links and stylesheets, event handlers,
   `javascript:` addresses. The check runs when the template is saved and again before every render, and the finished
   HTML is checked once more, so a tag cannot be put together from pieces at render time.

What the PDF engine may load is a separate guard: see core/pdf.py.
"""
import base64
import datetime
import decimal
import functools
import html as htmllib
import re

from django.template import Context, Engine, TemplateSyntaxError

from core.pdf import fonts_dir

MAX_HTML = 30_000
MAX_CSS = 10_000


class LetterProblem(Exception):
    """A letter template that cannot be used, with a reason the office can read."""


class LetterEngine(Engine):
    """Django's engine with only the plain tags (`if`, `for`, `with`, `now`...) and filters. `loader_tags` (include, extends,
    block) is left out of the defaults on purpose; no loaders and no tag libraries are set up either."""

    default_builtins = ["django.template.defaulttags", "django.template.defaultfilters"]


LETTER_ENGINE = LetterEngine(dirs=[], app_dirs=False, loaders=[], libraries={}, builtins=[], autoescape=True, debug=False)


# --- plain values ---------------------------------------------------------------------------------------------------

SCALARS = (str, int, float, bool, type(None), datetime.date, datetime.time, decimal.Decimal)


class Record(dict):
    """A small dictionary of plain values that prints as `text`, as the model it stands for did: `{{ programme }}` gives the
    programme's short name and `{{ programme.name }}` its full name."""

    def __init__(self, text, **values):
        super().__init__(values)
        self.text = str(text)

    def __str__(self):
        return self.text


def plain(value, depth=0):
    """`value` reduced to what a letter may see: text, numbers, dates, and lists or dictionaries of those. Anything else (a model,
    a function, a file) becomes empty text. Text is always returned as an ordinary string, never marked safe."""
    if isinstance(value, str):
        return str.__str__(value)
    if isinstance(value, SCALARS):
        return value
    if depth < 4:
        if isinstance(value, Record):
            return Record(value.text, **{str(key): plain(item, depth + 1) for key, item in value.items()})
        if isinstance(value, dict):
            return {str(key): plain(item, depth + 1) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [plain(item, depth + 1) for item in value]
    return ""


def programme_values(programme):
    return Record(programme.short_name, code=programme.code, short_name=programme.short_name, name=programme.name, level=programme.level)


def batch_values(batch):
    return Record(str(batch), label=batch.label, intake_year=batch.intake_year, expected_end_year=batch.expected_end_year, stage=batch.stage(),
                  year_of_study=batch.year_of_study(), current_semester=batch.current_semester(), status=batch.status)


def section_values(section):
    return Record(str(section), label=section.label, short_label=section.short_label) if section else None


def student_values(student):
    """The facts about a student that a letter may print. Nothing about the sign-in account."""
    return Record(
        student.full_name, full_name=student.full_name, du_enrolment_no=student.du_enrolment_no, exam_roll_no=student.exam_roll_no,
        email=student.email, phone=student.phone, gender=student.gender, date_of_birth=student.date_of_birth, joined_on=student.joined_on,
        status=student.status, is_phd=student.is_phd, class_label=student.class_label, programme=programme_values(student.programme),
        batch=batch_values(student.batch), section=section_values(student.section))


def request_values(req):
    """The facts about a Service Desk request that a letter may print (None when the letter is not for a request)."""
    if req is None:
        return None
    return Record(req.ref_no, ref_no=req.ref_no, purpose=req.purpose, details=plain(req.details), status=req.status, due_on=req.due_on,
                  service_type=Record(req.service_type.name, key=req.service_type.key, name=req.service_type.name))


# --- words and dates ------------------------------------------------------------------------------------------------

ORDINALS = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth"}
ROMAN = {1: "I", 2: "II", 3: "III", 4: "IV", 5: "V", 6: "VI", 7: "VII", 8: "VIII", 9: "IX", 10: "X"}
WORDS = {  # gender (from the verified profile) -> words a letter needs; anything else uses neutral words
    "female": {"relation": "daughter", "their": "her", "them": "her"},
    "male": {"relation": "son", "their": "his", "them": "him"},
}
NEUTRAL = {"relation": "child", "their": "their", "them": "them"}

MERGE_FIELDS = [  # shown next to the template editor
    ("student.full_name", "Name"), ("relation", "son, daughter or child"), ("profile.fathers_name", "Father's or guardian's name"),
    ("profile.mothers_name", "Mother's name"), ("dob", "Date of birth, e.g. 12 May 2003"), ("their", "his, her or their"),
    ("them", "him, her or them"), ("programme.name", "Programme"), ("batch.label", "Batch, e.g. 2025-27"),
    ("year_of_study", "first or second"), ("semester", "Semester in Roman numerals"), ("academic_year", "e.g. 2026-27"),
    ("purpose", "Purpose chosen by the student"), ("details.<key>", "Answers to this request's extra questions"),
    ("student.du_enrolment_no", "DU enrolment number"), ("student.exam_roll_no", "Examination roll number"),
    ("today", "Date of issue"),
]


def long_date(value):
    """"2001-05-12" or a date -> "12 May 2001". Anything else comes back unchanged."""
    if isinstance(value, str):
        try:
            value = datetime.date.fromisoformat(value)
        except ValueError:
            return value
    return f"{value.day} {value:%B %Y}" if isinstance(value, datetime.date) else value or ""


@functools.lru_cache(maxsize=1)
def screen_fonts():
    """The two letterhead fonts written into the page as data: addresses, for the on-screen preview. The preview sits in a frame
    with no origin of its own (see template_edit.html), where a browser refuses to fetch fonts from the site."""
    out = {}
    for key, name in (("sans", "instrument-sans"), ("display", "bricolage-grotesque")):
        try:
            out[key] = "data:font/woff2;base64," + base64.b64encode((fonts_dir() / f"{name}.woff2").read_bytes()).decode("ascii")
        except OSError:
            out[key] = ""  # the preview then uses a standard font
    return out


# --- the checks -----------------------------------------------------------------------------------------------------

BAD_DJANGO_TAGS = ("load", "include", "extends", "block", "debug", "ssi", "csrf_token", "url", "autoescape")
BAD_HTML_TAGS = ("script", "iframe", "frame", "frameset", "object", "embed", "applet", "link", "meta", "base", "style", "form")
DJANGO_TAG = re.compile(r"\{%[-+~\s]*(" + "|".join(BAD_DJANGO_TAGS) + r")\b", re.I)
MARKUP = re.compile(r"\{%.{0,400}?%\}|\{#.{0,400}?#\}|\{\{.{0,400}?\}\}", re.S)  # bounded, so odd input cannot make the search slow
SAFE_FILTER = re.compile(r"\|\s*safe(?:seq)?\b", re.I)
HTML_TAG = re.compile(r"<\s*/?\s*(%s)\b" % "|".join(BAD_HTML_TAGS), re.I)
EVENT_ATTRIBUTE = re.compile(r"<[a-z][^<>]*?[\s\"'/]on[a-z]{3,}\s*=", re.I | re.S)
CSS_URL = re.compile(r"url\(\s*([\"']?)(.{0,2000}?)\1\s*\)", re.I | re.S)


def html_problems(text):
    """Plain-English reasons this HTML may not be used in a letter: forbidden tags, event handlers, script addresses."""
    problems = [f"The <{tag.lower()}> tag is not allowed in a letter." for tag in dict.fromkeys(m.lower() for m in HTML_TAG.findall(text))]
    if EVENT_ATTRIBUTE.search(MARKUP.sub(" ", text)):
        problems.append("Event attributes such as onclick= are not allowed in a letter.")
    compact = re.sub(r"[\x00-\x20]+", "", htmllib.unescape(text)).lower()
    if any(word in compact for word in ("javascript:", "vbscript:", "data:text/html")):
        problems.append("Addresses that start with javascript: are not allowed in a letter.")
    return problems


def template_problems(html):
    """Plain-English reasons this letter wording may not be saved or rendered (an empty list means it is fine): the
    tags {% load %}, {% include %}, {% extends %}, {% debug %}, {% csrf_token %}, {% url %} and {% autoescape %}, the |safe filter,
    script, frames, outside links, event handlers and javascript: addresses, and any mistake that stops the wording from being read."""
    html = html or ""
    problems = []
    if len(html) > MAX_HTML:
        return [f"The letter is too long ({len(html):,} characters; the limit is {MAX_HTML:,})."]
    for tag in dict.fromkeys(m.lower() for m in DJANGO_TAG.findall(html)):
        problems.append("The tag {% " + tag + " %} is not allowed in a letter. Letters can use if, for, with, now and the standard filters.")
    if SAFE_FILTER.search(html):
        problems.append("The |safe filter is not allowed in a letter: what students type must stay plain text.")
    problems += html_problems(html)
    if not problems:
        try:
            LETTER_ENGINE.from_string(html)
        except TemplateSyntaxError as error:
            problems.append(f"A merge field or tag is not written correctly: {error}")
        except RecursionError:
            problems.append("The letter nests tags too deeply to be read.")
    return problems


def css_problems(css):
    """Plain-English reasons this extra styling may not be used in a letter (an empty list means it is fine)."""
    css = css or ""
    problems = []
    if len(css) > MAX_CSS:
        return [f"The extra styling is too long ({len(css):,} characters; the limit is {MAX_CSS:,})."]
    if "<" in css:
        problems.append("The extra styling cannot contain the < character.")
    if re.search(r"@import", css, re.I):
        problems.append("@import is not allowed in the extra styling.")
    if any(not m[1].strip().lower().startswith("data:") for m in CSS_URL.findall(css)):
        problems.append("The extra styling cannot load pictures or files from an address. Only data: addresses are allowed.")
    if re.search(r"expression\s*\(|javascript\s*:|behavior\s*:|-moz-binding", css, re.I):
        problems.append("The extra styling uses something that is not allowed.")
    return problems


def render_body(html, context):
    """The letter wording filled in from `context`, as HTML. The wording is checked again, the context is reduced to plain
    values, text is escaped, and the result is checked once more. Raises LetterProblem with a readable reason."""
    problems = template_problems(html)
    if problems:
        raise LetterProblem("This letter template cannot be used. " + " ".join(problems))
    try:
        body = LETTER_ENGINE.from_string(html).render(Context({str(key): plain(value) for key, value in context.items()}, autoescape=True))
    except Exception as error:  # noqa: BLE001 - a filter given the wrong kind of value, a loop over a number: the office reads why, nothing crashes
        raise LetterProblem(f"This letter could not be filled in: {error}") from error
    problems = html_problems(body)
    if problems:
        raise LetterProblem("This letter came out with something that is not allowed. " + " ".join(problems))
    return body
