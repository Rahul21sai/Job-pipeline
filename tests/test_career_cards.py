"""Offline contracts for employer-owned, shareable career dialogs."""

import pytest

from jobfinder.discover import career_cards

URL = "https://careers.talview.com/"


def card(key="data-science-intern", title="Data Science Intern", step="169798"):
    body = "Build, test and evaluate data science models with the engineering team. " * 4
    return f"""
    <a class="view" href="?role={key}" data-role="{title}" data-step="{step}">{title}</a>
    <dialog id="{key}" class="jd">
      <h2 id="{key}-title">{title}</h2>
      <ul class="jd-meta"><li>Data Science</li><li>Bengaluru, India</li><li>6-month internship</li></ul>
      <div class="jd-body"><p>{body}</p><p>Work with the team.</p></div>
      <footer><a class="btn apply" data-step="{step}" data-role="{title}"
         href="https://cx.talview.com/public-assessment?step_id={step}&amp;tid=288">Apply</a></footer>
    </dialog>"""


def parse(html):
    return career_cards.extract(html, URL, "Talview", "talview")


def test_multiple_roles_keep_separate_query_links_and_public_job_descriptions():
    jobs = parse(card() + card("staff-backend-engineer", "Staff Backend Engineer", "168952"))
    assert len(jobs) == len({j.board_posting_id for j in jobs}) == 2
    assert [j.url for j in jobs] == [URL + "?role=data-science-intern", URL + "?role=staff-backend-engineer"]
    first = jobs[0]
    assert (first.source, first.company, first.title) == ("static:talview", "Talview", "Data Science Intern")
    assert first.location == "Bengaluru, India"
    assert first.employment_type == "6-month internship"
    assert "Build, test" in first.description
    assert "assessment" not in first.description and not first.posted_at and not first.requisition_id


@pytest.mark.parametrize(("before", "after"), [
    ('class="view"', 'class="another"'),
    ('href="?role=', 'href="https://other.example/?role='),
    ('href="?role=data-science-intern"', 'href="?role=data-science-intern&amp;token=other"'),
    ('<dialog id="data-science-intern"', '<dialog id="other"'),
    ('Data Science Intern</h2>', 'Another title</h2>'),
    ('class="jd-body"', 'class="summary"'),
    ('Work with the team.', 'This role has been filled.'),
    ('class="btn apply"', 'class="btn apply" disabled'),
    ('cx.talview.com/', 'cx.talview.com.example.org/'),
    ('step_id=169798', 'step_id=123'),
    ('tid=288', 'tid=289'),
])
def test_rejects_uncorroborated_links(before, after):
    assert not parse(card().replace(before, after))


def test_ambiguous_or_inert_markup_does_not_confirm_a_role():
    assert not parse(card() + card())
    assert not parse("<template>" + card() + "</template>")
    assert not parse("<script>" + card() + "</script>")


@pytest.mark.parametrize(("url", "company"), [
    (URL, "Another company"),
    ("https://careers.talview.com.example.org/", "Talview"),
    (URL + "?role=another", "Talview"),
    ("https://www.adityabirlacapital.com/careers/jobs", "Aditya Birla Capital"),
])
def test_exact_source_and_employer_are_required(url, company):
    assert not career_cards.extract(card(), url, company, "talview")
