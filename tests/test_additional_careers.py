import asyncio

import pytest

from jobfinder.discover import additional_careers as a

PAGE = f"""
<h1>Together at ProofHub</h1>Open Opportunities
<div class="accordion-item shadow-sm">
<button>Engineering Openings for Chandigarh, IN</button>
<div class="accordion-body">
<a href="{a._APPLY}/">Jr. S/W Engineer - JavaScript (0-1 year)</a>
<a href="{a._APPLY}/">Product Analyst (2-4 years)</a>
<a href="{a._APPLY}/">Apply now!</a>
<a href="https://example.com/">QA (1-2 years)</a>
</div></div>
"""
FORM = """
<h1>Explore Your Potential</h1>
<form class="forminator-custom-form" style="display:none">
<label>Applying for? *</label><select>
<option>Jr. Software Engineer - JavaScript (0-1 year) - Chandigarh, IN</option>
</select><label>Relevant experience *</label>
<label>Attach your resume</label><input type="file"><button>Send Message</button></form>
"""


def test_only_current_roles_with_application_choice(monkeypatch):
    async def reader(url):
        async def read(link):
            return {a._URL: PAGE, a._APPLY: FORM}[link]
        return read

    monkeypatch.setattr(a.enterprise_cards, "_reader", reader)
    row, = asyncio.run(a._check())
    assert row.title == "Jr. S/W Engineer - JavaScript (0-1 year)"
    assert row.location == "Chandigarh, IN"
    assert row.url.startswith(a._URL + "#:~:text=Jr.%20S%2FW")
    assert len(a._proofhub(PAGE)) == 2


def test_closed_roles_or_missing_application_are_excluded():
    assert not a._proofhub(PAGE + " Applications closed")
    assert not a._choices(FORM.replace("Send Message", "Closed"))
    assert not a._choices(FORM.replace("Applying for?", "Contact us"))


def test_different_employer_is_rejected():
    with pytest.raises(a.watch.WatchError):
        a.jobs(a._URL, "Other", "proofhub")
