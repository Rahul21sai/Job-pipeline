"""Server-rendered market filters. Read-only, usable without scripts or a CDN."""

from __future__ import annotations

from html import escape
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse

from . import market, store
from .eligibility import is_qa_title

router = APIRouter()
PER_PAGE = 40
_GATE = {
    "eligible": "Meets initial checks",
    "needs_eyeball": "Needs review",
    "rejected": "Ruled out",
    "ungated": "Not assessed",
}


def _opt(name, title, items, current):
    options = ['<option value="">All</option>']
    for k, label in items.items():
        sel = " selected" if k == current else ""
        options.append(f'<option value="{escape(k)}"{sel}>{escape(label)}</option>')
    return f'<label>{escape(title)}<select name="{name}">' + "".join(options) + "</select></label>"


_STYLE = """
:root{color-scheme:light dark;--bg:#f6f7f2;--ink:#18271f;--panel:#fff;--muted:#536559;
--border:#dce4dc;--accent:#153e32;--tag:#e6f0e7}
@media(prefers-color-scheme:dark){:root{--bg:#15201e;--ink:#e5f3ed;--panel:#202e2a;
--muted:#b5cac2;--border:#51675e;--accent:#9ae3bf;--tag:#253d32}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.5 Inter,"Segoe UI",system-ui,sans-serif}main{max-width:1080px;margin:auto;padding:25px}
a{color:var(--accent)}nav,footer{display:flex;align-items:center;gap:1em;flex-wrap:wrap}
nav{padding-bottom:18px;border-bottom:1px solid var(--border)}nav strong{margin-right:auto;font-size:1.1rem}nav strong a{text-decoration:none}
h1,h2{font-family:Georgia,serif;font-weight:400}h1{font-size:clamp(2em,6vw,3.1em);letter-spacing:-.045em;line-height:1.1;margin:.4em 0}
h2{margin:.2em 0;font-size:1.2em}p{margin:.45em 0}
.counts,form{display:flex;flex-wrap:wrap;gap:12px;margin:20px 0}.counts div,article,form{
background:var(--panel);border:1px solid var(--border);border-radius:13px;padding:16px}
.counts div{flex:1;min-width:135px}.counts strong{display:block;font-size:1.5em}
label{display:grid;gap:3px;font-size:.83em;font-weight:600}input,select,button{font:inherit;
border:1px solid var(--border);border-radius:6px;padding:6px;color:var(--ink);background:var(--panel)}
button{align-self:end;background:var(--accent);color:var(--panel);cursor:pointer}
article{margin:8px 0}.chip{display:inline-block;background:var(--tag);border-radius:10px;
padding:2px 8px;font-size:.8em;margin:3px 3px 3px 0}small,.muted{color:var(--muted)}
a:focus-visible,input:focus-visible,button:focus-visible,select:focus-visible{outline:3px solid #497d5b;outline-offset:2px}
footer{margin:14px 0}.empty{padding:20px 0}.num{font-variant-numeric:tabular-nums}
"""


@router.get("/markets", response_class=HTMLResponse)
def markets(
    area: str = "",
    tag: str = "",
    origin: str = "",
    gate: str = "",
    q: str = Query("", max_length=150),
    page: int = Query(1, ge=1, le=100000),
):
    for value, names in (
        (area, market.MARKETS),
        (tag, market.TAG_LABELS),
        (origin, market.SOURCE_KINDS),
        (gate, _GATE),
    ):
        if value and value not in names:
            raise HTTPException(422, "Unknown filter")
    evidence = market.load_evidence()
    where, params = [store.active_job_sql()], []
    if q.strip():
        where.append("instr(lower(company || ' ' || title), lower(?)) > 0")
        params.append(q.strip())
    if gate:
        where.append("coalesce(eligibility,'ungated') = ?")
        params.append(gate)
    sql = (
        "SELECT id, company, title, location, url, description, source, "
        "posted_at, first_published, annual_base_min, annual_base_currency, workplace_type, "
        "first_seen, eligibility FROM jobs"
    )
    sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY first_seen DESC, id DESC"
    found, items = 0, []
    with store.session() as conn:
        counts = market.coverage(conn)
        for row in conn.execute(sql, params):
            if gate != "rejected" and is_qa_title(row["title"]):
                continue
            info = market.segment(row, evidence=evidence)
            if (
                (area and area != info["market"])
                or (tag and tag not in info["company_tag_keys"])
                or (origin and origin != info["source_kind"])
            ):
                continue
            found += 1
            if (page - 1) * PER_PAGE < found <= page * PER_PAGE:
                items.append((row, info))
    cards = []
    for row, info in items:
        title, employer = escape(row["title"]), escape(row["company"])
        url = market.public_link(row["url"])
        heading = f'<a href="{escape(url)}" rel="noreferrer">{title}</a>' if url else title
        gate_label = _GATE.get(row["eligibility"] or "ungated", "Not assessed")
        if row["eligibility"] == "eligible" and info["market"] in (
            "remote_unknown",
            "unknown",
            "remote_us",
            "remote_other",
            "international",
        ):
            gate_label += " · confirm work location"
        labels = [info["market_label"], gate_label, *info["company_tags"]]
        badges = "".join(f'<span class="chip">{escape(s)}</span>' for s in labels)
        first = escape(info["first_seen"]) or "unknown"
        source_date = (
            " · " + escape(info["date_kind"].capitalize()) + " " + escape(info["source_date"])
            if info["source_date"]
            else " · Source date unavailable"
        )
        if info["posted_at"] and info["date_kind"] != "published":
            source_date = f" · First published {escape(info['posted_at'])}" + source_date
        proofs = " ".join(
            f'<a href="{escape(p["url"])}" rel="noreferrer">{escape(p["label"])}</a>'
            for p in info["proofs"]
        )
        source = escape(info["source_label"])
        if info["source_url"]:
            source = f'<a href="{escape(info["source_url"])}" rel="noreferrer">{source}</a>'
        cards.append(
            f"<article><small>{employer}</small><h2>{heading}</h2>"
            f"<p>{escape(row['location'] or 'No location provided')} · "
            f"{source}</p>{badges}<p><small>First seen {first}"
            f"{source_date} · Job #{row['id']}</small></p>"
            + (f"<small>Evidence · {proofs}</small>" if proofs else "")
            + "</article>"
        )
    filters = "".join(
        (
            _opt("area", "Work location", market.MARKETS, area),
            _opt("tag", "Company and pay", market.TAG_LABELS, tag),
            _opt("origin", "Source", market.SOURCE_KINDS, origin),
            _opt("gate", "Eligibility", _GATE, gate),
        )
    )

    def link(p, label):
        query = urlencode(dict(q=q, area=area, tag=tag, origin=origin, gate=gate, page=p))
        return f'<a href="?{escape(query)}">{label}</a>'

    footer = (link(page - 1, "Previous") if page > 1 else "") + (
        link(page + 1, "Next") if found > page * PER_PAGE else ""
    )
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Job markets · RoleTrail</title>
<style>{_STYLE}</style></head><body><main><nav aria-label="RoleTrail"><strong><a href="/">RoleTrail</a></strong><a href="/leads">Research inbox</a>
<a href="/tracker">Application tracker</a><a href="/outreach">Outreach</a></nav>
<h1>Job markets</h1><p>Find saved roles by work location, company evidence and source.</p>
<div class="counts"><div><strong>{counts["target_names"]:,}</strong>Target names</div>
<div><strong>{counts["registered_boards"]:,}</strong>Boards in the verified registry</div>
<div><strong>{counts["saved_jobs"]:,}</strong>Saved job listings</div></div>
<p class="muted">A target or registered board can have zero openings. Check the employer’s
listing for current availability and work authorization.</p>
<form action="/markets" method="get"><label>Company or role<input name="q" maxlength="150"
value="{escape(q)}" placeholder="e.g. AI Engineer"></label>{filters}<button>Filter jobs</button>
<a href="/markets">Clear</a></form><strong class="num">{found:,} matching saved jobs</strong>
<span class="muted"> · newest discoveries first</span>{"".join(cards) or '<p class="empty">No results on this page. Clear filters or run a discovery sweep from the dashboard.</p>'}
<footer>{footer}</footer></main></body></html>"""
