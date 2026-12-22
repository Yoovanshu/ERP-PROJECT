"""/.well-known/security.txt (for scanners and researchers) and /security/ (the page for people)."""
import datetime

TXT = "/.well-known/security.txt"


def fields(response):
    return dict(line.split(": ", 1) for line in response.content.decode().splitlines() if line)


def test_security_txt_is_plain_utf_8_text_open_to_everyone(client, db):
    response = client.get(TXT)
    assert response.status_code == 200
    assert response["Content-Type"] == "text/plain; charset=utf-8"
    assert response.content.decode().endswith("\n")


def test_security_txt_has_the_fields_the_standard_asks_for(client, db, settings):
    settings.SITE_URL = "https://commerce.example.org"
    found = fields(client.get(TXT))
    assert found["Contact"] == "mailto:website@commerce.example"
    assert found["Preferred-Languages"] == "en, hi"
    assert found["Canonical"] == "https://commerce.example.org/.well-known/security.txt"
    assert found["Policy"] == "https://commerce.example.org/security/"
    assert set(found) == {"Contact", "Expires", "Preferred-Languages", "Canonical", "Policy"}


def test_the_contact_can_be_set_in_the_environment(client, db, settings):
    settings.SECURITY_CONTACT = "https://commerce.example.org/report"
    assert fields(client.get(TXT))["Contact"] == "https://commerce.example.org/report"


def test_without_an_expiry_setting_the_file_says_one_year_from_now(client, db, settings):
    settings.SECURITY_TXT_EXPIRES = ""
    expires = datetime.datetime.strptime(fields(client.get(TXT))["Expires"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    ahead = expires - datetime.datetime.now(datetime.timezone.utc)
    assert datetime.timedelta(days=364) < ahead <= datetime.timedelta(days=365)


def test_an_expiry_setting_is_used_as_it_is(client, db, settings):
    settings.SECURITY_TXT_EXPIRES = "2027-06-30T18:29:00Z"
    assert fields(client.get(TXT))["Expires"] == "2027-06-30T18:29:00Z"


def test_the_page_for_people_says_how_to_report_and_what_is_promised(client, db):
    response = client.get("/security/")
    page = response.content.decode()
    assert response.status_code == 200
    assert "Reporting a security problem" in page
    assert 'href="mailto:website@commerce.example"' in page
    for promise in ("within 3 working days", "Computer Centre", "What to include", "What not to do", "Do not slow the site down"):
        assert promise in page
    assert chr(0x2014) not in page  # the project writes no em dashes


def test_the_page_uses_the_contact_setting_too(client, db, settings):
    settings.SECURITY_CONTACT = "mailto:security@example.org"
    assert 'href="mailto:security@example.org"' in client.get("/security/").content.decode()


def test_the_page_links_to_the_machine_readable_file(client, db):
    assert f'href="{TXT}"' in client.get("/security/").content.decode()
