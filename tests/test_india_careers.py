import asyncio

import pytest

from jobfinder.discover import india_careers as b


def page(markup):
    return b._Page("<html>" + markup + "</html>").root


def test_indifi_requires_distinct_employer_specific_application():
    def card(title, dc="indifi", key="req1"):
        return (
            f'<div class="panel panel-default"><h3>{title}<span>Gurgram, India</span></h3>'
            f'<a href="https://app.hrone.cloud/apply-job?appId=id&dc={dc}&rqt=req&pid={key}&cc=cc&fm=CR">'
            'Apply Now</a></div>'
        )

    head = "<title>Careers at Indifi</title>"
    markup = head + card("Java Developer") + card("Analyst", "other", "req2")
    role, = b._indifi(page(markup))
    assert role.title == "Java Developer" and role.location == "Gurugram, India"
    assert not b._indifi(page(markup + card("Product Designer")))
    assert not b._indifi(page(markup.replace("Java Developer", "Job closed")))
    assert not b._indifi(page(markup.replace("app.hrone.cloud", "app.hrone.cloud.example")))


def test_nurture_requires_open_paid_cohort():
    markup = (
        "<title>KreditBee Nurture</title><p>KreditBee Nurture · Software engineering · Bengaluru · 2027</p>"
        '<p>monthly stipend Apply to Nurture 2027</p><button type="submit">Submit application</button>'
    )
    role, = b._nurture(page(markup))
    assert role.title == "Software Engineering Graduate Program – Nurture 2027"
    for closed in (markup + "Applications closed", markup.replace("2027", "2025"),
                   markup.replace("<button", "<button disabled")):
        assert not b._nurture(page(closed))


def test_invideo_checks_public_role_only():
    card = '<a href="/roles/ai-engineer"><p>AI Engineer</p></a>'
    root = page("<title>invideo careers</title>" + card * 2 + card.replace("/roles/", "//other/roles/"))
    detail = ('<h1>AI Engineer</h1><p>Engineering · Mumbai · Full time · 10 positions</p>'
              '<a href="/login">Apply with your agent</a>')
    seen = []

    async def read(url):
        seen.append(url)
        return detail

    role, = asyncio.run(b._invideo(root, read))
    assert role.location == "Mumbai"
    assert seen == ["https://careers.invideo.io/roles/ai-engineer"]
    detail += "<p>Position filled</p>"
    assert not asyncio.run(b._invideo(root, read))


def test_unregistered_page_rejected():
    with pytest.raises(b.watch.WatchError):
        b.jobs("https://example.org", "Indifi", "indifi")


def test_motherson_requires_positive_slots_and_matching_role_choice():
    markup = (
        "<title>Motherson Technology Services</title>"
        '<div class="elementor-accordion-item">C# Engineer-Cloud Openings - 02 Skills : '
        + "Write code and tests. " * 10
        + 'Location : Bangalore <a href="#apply">Apply Now</a></div>'
        '<form><select><option>C# Engineer - Cloud</option></select></form>'
    )
    role, = b._inline(page(markup), "motherson-it")
    assert role.location == "Bangalore"
    assert role.url.endswith("#:~:text=C%23%20Engineer%2DCloud")
    assert not b._inline(page(markup.replace("02", "00")), "motherson-it")
    assert not b._inline(page(markup.replace("<option>C#", "<option>Python")), "motherson-it")


def test_policybazaar_excludes_generic_resume_collection():
    markup = (
        "<title>Careers - Policybazaar</title>"
        '<ul class="ijp"><li><p class="heading">Sales Consultant</p>'
        'Role: Assist customers. Eligibility: Graduates.'
        '<span class="applynow"><a>Apply now</a></span></li></ul>'
        '<form><select><option>Sales Consultant</option></select></form>'
    )
    role, = b._inline(page(markup), "policybazaar")
    assert role.title == "Sales Consultant"
    assert not b._inline(page(markup.replace("Eligibility:", "")), "policybazaar")


def test_sap_accepts_short_descriptions_with_skills_and_experience():
    card = (
        '<div class="elementor-accordion-item">SAP PM Openings - 02 '
        'Skills : 5+ years in SAP PM with implementation experience '
        'Experiences : 6+ Years Location : Bangalore <a href="#apply">Apply Now</a></div>'
    )
    markup = (
        "<title>SAP - Motherson Technology Services</title>" + card
        + '<form><select><option>SAP PM</option></select></form>'
    )
    role, = b._inline(page(markup), "motherson-sap")
    assert role.title == "SAP PM"
    assert not b._inline(page(markup.replace("Skills :", "")), "motherson-sap")
    conflicting = markup + card.replace("6+ Years", "2+ Years")
    assert not b._inline(page(conflicting), "motherson-sap")
