import pytest

from jobfinder import employer_scopes as scopes
from jobfinder.discover import ats_boards, product_cards, static_jobs


def _field(identifier, name, value):
    return dict(id=identifier, name=name, value_type="single_select", value=value)


def test_only_reviewed_fields_of_a_single_approved_tenant():
    def parse(token, fields):
        one = dict(id=1, title="Engineer", metadata=fields)
        return ats_boards.greenhouse(token, "Parent", get_json=lambda _: {"jobs": [one]})[0].department

    unit = _field(5039617008, "Business Unit", "Square")
    assert parse("block", [unit]) == "Square"
    assert parse("other", [unit]) == ""
    for invalid in [None, {}, [unit, unit], [dict(unit, value=["Square"])], [dict(unit, id=42)],
                    [dict(unit, name="Brands")], [dict(unit, value_type="multi_select")]]:
        assert parse("block", invalid) == ""
    family = _field(174556, "Job Family", "Software Engineering")
    umbrella = _field(40636812, "Umbrella Corp:", "Deliveroo")
    assert parse("deliveroo", [family, umbrella]) == "Software Engineering"
    wolt = dict(id=1, title="Engineer", metadata=[family, dict(umbrella, value="Wolt")])
    assert not ats_boards.greenhouse("deliveroo", "Deliveroo", get_json=lambda _: {"jobs": [wolt]})
    assert parse("deliveroo", [family]) == ""
    assert parse("ocadogroup", [_field(6609916101, "Job Family", "Software")]) == "Software"


def test_ocadogroup_requires_explicit_division_in_current_description():
    def payload(url):
        assert url.endswith("ocadogroup/jobs?content=true")
        return {"jobs": [
            {"id": 1, "title": "Engineer", "metadata": [], "content": "In the Logistics area of Ocado Technology"},
            {"id": 2, "title": "Engineer", "metadata": [], "content": "We work with Ocado Technology."},
        ]}
    one, two = ats_boards.greenhouse("ocadogroup", "Ocado Group", get_json=payload)
    assert one.department == "Ocado Technology"
    assert not one.description and not two.department


def test_atlassian_job_gallery_source_and_conflicting_cards():
    url = "https://www.atlassian.com/company/careers/all-jobs"
    row = ('<tr><td><a href="/company/careers/details/27121" data-event-container="careersGallery">'
           'Senior Principal Software Engineer JIRA Search</a></td><td>Bengaluru or Remote</td></tr>')
    job, = static_jobs.extract(row + row, url, "Atlassian", "atlassian")
    assert job.board_posting_id == "27121" and job.location == "Bengaluru or Remote"
    assert job.url == "https://www.atlassian.com/company/careers/details/27121"
    assert not static_jobs.extract(row + row.replace("Bengaluru", "Sydney"), url, "Atlassian", "atlassian")
    assert not static_jobs.extract(row, url, "Trello", "atlassian")
    assert not static_jobs.extract(row.replace("/details/", "/news/"), url, "Atlassian", "atlassian")


@pytest.mark.parametrize("label,value,negative", [
    ("Deliveroo Tech", "Software Engineering", "Sales"),
    ("Jira Software", "Senior Principal Software Engineer JIRA Search", "Jira Service Management"),
    ("Trello", "Account Associate, Trello (Renewals)", "Account Associate"),
    ("Ocado Technology", "Ocado Technology", "Software"),
    ("Square (Block Inc.)", "Square", "Cash"),
    ("Elastic Security", "Senior Director, Endpoint Security & XDR", "US National Security"),
    ("Elastic Cloud", "Product Manager, Self Service Cloud", "Salesforce Revenue Cloud"),
    ("Duo Security (Cisco)", "Account Executive – Identity Security (Duo)", "Account Executive"),
    ("Helpshift", "Helpshift", ""),
    ("Coda", "Engineer, Superhuman Docs", "Engineer, Superhuman Mail"),
    ("Crowe (Tech Services)", "Consultant, Technology Risk", "Tax Consultant"),
    ("Deloitte (consulting & tech)", "USI-EH27-Consulting-EP-SAP", "Technology Sales"),
    ("Acko Insurance", "Motor Claims", "Finance"),
    ("Acko Tech", "Senior InfoSec Analyst", "Senior Manager"),
    ("KPMG Advisory Services", "Manager Accounting advisory", "Audit Manager"),
    ("Dell Technologies (Services)", "Advisor, Services Project/Program Management", "Sales"),
    ("Grant Thornton (Tech & Consulting)", "Enterprise Technology M&A Director", "Audit Graduate"),
    ("Saviant Tech", "Solution Engineer", "Demand Generation Executive"),
])
def test_scope_needs_a_current_board_and_matching_seed(label, value, negative):
    source, rule = next((k, rule) for k, rules in scopes._RULES.items() for rule in rules if rule.label == label)
    row = dict(source=source, company=rule.employer, url=rule.prefix + "123", title="", department="")
    row[rule.field] = value
    registry = {label: {"url": rule.seed}}
    tenants = {source: rule.employer}
    assert scopes.owners(row, registry, tenants) == {label}
    assert not scopes.owners(row, registry, {})
    assert not scopes.owners(row, {label: {"url": rule.seed + "/other"}}, tenants)
    for changes in [{"url": "https://example.com"}, {"company": "Other"}, {rule.field: negative}]:
        assert not scopes.owners({**row, **changes}, registry, tenants)


def test_google_career_card_is_specific_to_product_and_matching_detail():
    slug = "google-deepmind"
    company, url, _ = product_cards.TARGETS[slug]
    html = ('<h3>Engineer, DeepMind</h3><i>corporate_fare</i><span>Google</span>'
            '<i>place</i><span>Bangalore, India</span><i>bar_chart</i><span>Mid</span>'
            '<h4>Minimum qualifications</h4>'
            '<a href="jobs/results/98620396202271430-engineer-deepmind?q=test" '
            'aria-label="Learn more about Engineer, DeepMind"></a>')
    job, = static_jobs.extract(html + html, url, company, slug)
    assert job.location == "Bangalore, India"
    assert job.url.endswith("/jobs/results/98620396202271430-engineer-deepmind")
    uk = html.replace("Google", "DeepMind").replace("bar_chart", "DeepMind | Bangalore, India")
    assert static_jobs.extract(uk, url, company, slug)[0].location == "Bangalore, India"
    assert not static_jobs.extract(html, url, "Other", slug)
    assert not static_jobs.extract(html, url + "&other=x", company, slug)
    for old, new in [("DeepMind", "Search"), ("-deepmind?", "-other?"), ("Google", "Third Party"),
                     ("jobs/results", "https://elsewhere"), ("Learn more about", "Apply now")]:
        assert not static_jobs.extract(html.replace(old, new), url, company, slug)


def test_saviant_uses_job_links_only():
    slug = "saviant"
    company, url, _ = product_cards.TARGETS[slug]
    html = '<h4 class="job-title"><a href="/current-openings/solution-engineer.aspx">Solution Engineer</a></h4>'
    assert product_cards.extract(html, url, company, slug)[0].title == "Solution Engineer"
    for old, new in [("job-title", "menu"), ("solution-engineer", "closed"), ("/current", "//other/current")]:
        assert not product_cards.extract(html.replace(old, new), url, company, slug)


def test_hike_requires_role_and_matching_application_paths():
    html = ('<div class="public-job-card"><a href="/jobs/JOB-12345678">Product Intern</a>'
            '<div class="meta"><span>Product</span><span class="meta-dot"></span><span>India</span></div>'
            '<a href="/jobs/JOB-12345678/apply">Apply</a></div>')
    url = "https://careers.hikeapp.com/jobs"
    job, = static_jobs.extract(html, url, "Hike", "hike")
    assert job.url == url + "/JOB-12345678" and job.location == "India"
    assert not static_jobs.extract(html.replace("78/apply", "79/apply"), url, "Hike", "hike")
    assert not static_jobs.extract(html, url, "Other", "hike")


def test_aufait_requires_public_card_and_location():
    url = "https://aufaittechnologies.com/careers/"
    html = ('<a href="https://aufaittechnologies.com/job/ai-engineer/" class="lifecycle-card">'
            '<h4 class="card-title-text">AI Engineer</h4><p class="card-desc-text">Calicut - Full time</p></a>')
    args = url, "Aufait Technologies", "aufait"
    job, = static_jobs.extract(html + html, *args)
    assert job.location == "Calicut"
    for value in [html.replace(".com", ".org"), html.replace("card-desc-text", "other"),
                  html + html.replace("Calicut", "Bangalore"), "<template>" + html + "</template>"]:
        assert not static_jobs.extract(value, *args)


def test_hoteltonight_requires_reviewed_requisition_and_active_airbnb_tenant():
    url = "https://careers.airbnb.com/positions/8502033?gh_jid=8502033"
    row = dict(source="greenhouse:airbnb", company="Airbnb", url=url, title="Market Manager, Hotels")
    registry = {"HotelTonight": {"url": "https://hoteltonight.com"}}
    tenants = {"greenhouse:airbnb": "Airbnb"}
    assert scopes.owners(row, registry, tenants) == {"HotelTonight"}
    assert not scopes.owners(row, registry, {})
    for change in [dict(title="Market Manager"), dict(url=url.replace("8502033", "8501288")),
                   dict(url=url+"9"), dict(company="Other")]:
        assert not scopes.owners({**row, **change}, registry, tenants)
