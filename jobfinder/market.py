"""Shared labels for the local market explorer, email and eligibility checks.

Labels describe evidence in a saved posting. They are independent of the user's
work authorization and never turn a target-company mention into an opening.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from . import config


MARKETS = {
    "india": "India · local listing",
    "remote_india": "Remote · India",
    "remote_worldwide": "Remote · Worldwide",
    "remote_us": "Remote · US location",
    "remote_other": "Remote · other countries or regions",
    "remote_unknown": "Remote · country needs checking",
    "international": "Outside India · local listing",
    "unknown": "Work location unclear",
}
SOURCE_KINDS = {
    "official": "Employer career board",
    "discovery": "Job board or feed",
    "manual": "Added by hand",
    "unknown": "Source unclassified",
}
TAG_LABELS = {
    "startup": "Startup",
    "fortune500": "Fortune 500",
    "high_pay": "Pay meets target",
    "unclassified": "Unclassified",
}
_OFFICIAL = frozenset(
    (
        "greenhouse",
        "lever",
        "ashby",
        "smartrecruiters",
        "workable",
        "recruitee",
        "breezy",
        "bamboohr",
        "keka",
        "darwinbox",
        "zoho",
        "zoho-in",
        "static",
        "workday",
        "oracle",
        "goldman",
        "amazon",
        "apple",
        "amd",
        "atlassian",
    )
)
_POSTED = _OFFICIAL - {"greenhouse", "lever", "workday", "static"}
_DISCOVERY = frozenset(("page", "rss", "adzuna", "careerjet", "unstop", "himalayas",
                        "remotive", "remoteok", "weworkremotely", "jobsinblr", "earlyapply", "clanx"))
HIMALAYAS_URL = "https://himalayas.app/"
_PUBLISHERS = {
    "himalayas": ("Himalayas", HIMALAYAS_URL), "weworkremotely": ("We Work Remotely", "https://weworkremotely.com/"),
    "remoteok": ("Remote OK", "https://remoteok.com/"), "remotive": ("Remotive", "https://remotive.com/"),
    "jobsinblr": ("Jobs in BLR", "https://jobsinblr.in/"),
    "clanx": ("ClanX", "https://jobs.clanx.ai/"),
    "earlyapply": ("EarlyApply", "https://earlyapply.site/"),
}

_IN = re.compile(
    r"\b(india|bengaluru|bangalore|hyderabad|gurugram|gurgaon|"
    r"mumbai|pune|chennai|delhi|noida|kolkata|ahmedabad|kochi|guwahati|jaipur|"
    r"thane|nagpur|coimbatore|chandigarh|bhubaneswar|ghaziabad|patna|trivandrum|thiruvananthapuram)\b"
)
_US = re.compile(
    r"\b(united states(?: of america)?|u\.?s\.?a?\b|california|"
    r"new york|san francisco|seattle|austin|boston|chicago|texas)\b"
)
_OTHER = re.compile(
    r"\b(canada|mexico|united kingdom|uk|u\.k|england|london|"
    r"britain|australia|new zealand|germany|berlin|france|paris|"
    r"singapore|japan|ireland|poland|portugal|spain|italy|israel|"
    r"pakistan|bangladesh|sri lanka|nepal|brazil|netherlands|switzerland|sweden|china|uae|dubai|"
    r"vietnam|philippines|indonesia|south korea|europe|emea|"
    r"north america|south america|americas|latam|european union|eu)\b"
)
_WORLD = re.compile(
    r"\b(worldwide|global(?:ly)?|anywhere(?: in the world)?|"
    r"any country|all countries)\b"
)
_REMOTE = re.compile(r"\b(remote(?:ly)?|work from home|wfh|work from anywhere)\b")
_NEG_REMOTE = re.compile(
    r"\b(non[- ]remote|not remote|no remote|on[- ]?site only|"
    r"remote (?:work )?(?:is )?not (?:available|permitted))\b"
)
_AMBIG = re.compile(
    r"\b(except|excluding|excludes|outside|not including|"
    r"subject to|selected|select countries|time ?zones?|office only)\b"
)
# Only a condition about a candidate's residence can override the job location.
# A mention of a US customer, a company office, or a timezone cannot do so.
_RESIDENCY = re.compile(
    r"\b(?:must|need to|required to)\s+(?:currently\s+)?"
    r"(?:reside|live|be (?:based|located|resident))\s+in\s+"
    r"(?:one of\s+)?(?:the\s+)?([^.!?;\n]{1,75})",
    re.I,
)


def _fold(text):
    return " ".join(unicodedata.normalize("NFKC", str(text or "")).casefold().split())


def _name(text):
    # Exact identities only. Removing 'India' or 'Labs', for example, can
    # accidentally attach a parent's Fortune rank to an unrelated legal entity.
    return re.sub(r"[^\w]+", " ", _fold(text)).strip()


def field(row, name):
    try:
        value = row[name]
    except (KeyError, IndexError, TypeError):
        value = getattr(row, name, "")
    return str(value or "")


def public_link(url):
    if (
        not isinstance(url, str)
        or url != url.strip()
        or any(ch.isspace() or ord(ch) < 32 or ch == "\\" for ch in url)
    ):
        return ""
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme in ("https", "http")
            and parsed.hostname
            and not (parsed.username or parsed.password)
        ):
            return url
    except ValueError:
        pass
    return ""


def work_location(job):
    loc = field(job, "location")
    mode = field(job, "workplace_type").strip().capitalize()
    if mode in ("Remote", "Hybrid") and mode.lower() not in loc.lower():
        return f"{mode} - {loc}" if loc else mode
    if mode in ("Onsite", "On-site") and _REMOTE.search(_fold(loc)):
        return f"On-site only - {loc}"
    return loc


def remote_from_bengaluru(location, description=""):
    """Check the scope of an India remote result, including city restrictions."""
    places = set(_IN.findall(_fold(location)))
    for match in _RESIDENCY.finditer(description or ""):
        restricted = set(_IN.findall(_fold(match[1])))
        if restricted and restricted.isdisjoint({"india", "bengaluru", "bangalore"}):
            return False
        places.update(restricted)
    return bool(places & {"bengaluru", "bangalore"}) or places == {"india"}


def is_india_location(location):
    """Use the same location-only rule for Fresh openings and source health."""
    return market_area(location) in ("india", "remote_india")


def market_area(location, description="", *, distinguish_worldwide=False):
    """Return the geography explicitly supported by the work-location field.

    APAC and bare Remote need a check. Neither guarantees Indian payroll.
    Competing countries stay visible even when the candidate can't apply.
    """
    loc = _fold(location)
    india, us, other = (bool(p.search(loc)) for p in (_IN, _US, _OTHER))
    if not _REMOTE.search(loc) or _NEG_REMOTE.search(loc) or "hybrid" in loc:
        if india:
            return "india"
        return "international" if us or other else "unknown"
    if (
        _AMBIG.search(loc)
        or re.search(r"\b(?:no|not|except) (?:in |from )?india\b", loc)
        or (india and (us or other) and ("only" in loc or not re.search(r"\bindia\b", loc)))
    ):
        return "remote_unknown"
    desc = str(description or "")
    if re.search(
        r"\b(?:except|excluding|cannot hire (?:from|in)|not (?:open|available) to)"
        r"\s+(?:candidates (?:in|from) )?india\b",
        desc,
        re.I,
    ):
        return "remote_unknown"
    restricted = set()
    for match in _RESIDENCY.finditer(desc):
        scope = _fold(match[1])
        # Multiple jurisdictions or a conjunction may describe alternate terms.
        if re.search(r"\bor\b", scope) or _AMBIG.search(scope):
            return "remote_unknown"
        region = [
            key
            for key, pattern in (
                ("remote_india", _IN),
                ("remote_us", _US),
                ("remote_other", _OTHER),
            )
            if pattern.search(scope)
        ]
        if len(region) != 1:
            return "remote_unknown"
        if (
            (india and region[0] != "remote_india")
            or (us and region[0] != "remote_us")
            or (other and region[0] != "remote_other")
        ):
            return "remote_unknown"
        restricted.add(region[0])
    if restricted:
        return restricted.pop() if len(restricted) == 1 else "remote_unknown"
    if india:
        return "remote_india"
    if other:
        return "remote_other"
    if us:
        return "remote_us"
    # Qualifiers after a worldwide label may qualify the geography (e.g.
    # 'worldwide - approved countries only'). Admit only unqualified forms.
    remainder = _WORLD.sub(" ", _REMOTE.sub(" ", loc))
    if _WORLD.search(loc) and all(
        w in {"fully", "from", "work", "in", "the"} for w in re.findall(r"[a-z0-9]+", remainder)
    ):
        return "remote_worldwide" if distinguish_worldwide else "remote_india"
    return "remote_unknown"


def _jsonfile(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _valid_date(value):
    try:
        parsed = date.fromisoformat(value)
        return parsed.isoformat() == value
    except (ValueError, TypeError):
        return False


def _amount(value):
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(value)
        and value > 0
    )


def load_evidence(path=None):
    """Index a reviewed local manifest. Absent optional data means no label."""
    raw = _jsonfile(path or config.DATA_DIR / "market-evidence.json") or {}
    index = {"companies": {}, "salaries": {}, "thresholds": {}}
    if not isinstance(raw, dict):
        return index
    thresholds = raw.get("annual_base_targets", {})
    if isinstance(thresholds, dict):
        for currency, value in thresholds.items():
            if re.fullmatch("[A-Z]{3}", currency) and _amount(value):
                index["thresholds"][currency] = value
    # Optional private overrides for currency-specific pay targets. No currency
    # conversion, total compensation or community estimates enter the comparison.
    for code in ("USD", "INR"):
        override = config.env(f"JF_ANNUAL_BASE_{code}")
        if override:
            index["thresholds"].pop(code, None)
            try:
                value = float(override)
            except ValueError:
                continue
            if _amount(value):
                index["thresholds"][code] = value
    entries = raw.get("records")
    for rec in entries if isinstance(entries, list) else []:
        if not isinstance(rec, dict):
            continue
        company, kind = rec.get("company"), rec.get("kind")
        if not isinstance(company, str) or not _name(company):
            continue
        if not public_link(rec.get("source_url")) or not _valid_date(rec.get("as_of")):
            continue
        if kind == "fortune500" and not (
            type(rec.get("edition")) is int and 1955 <= rec["edition"] <= 2500
        ):
            continue
        if kind in ("fortune500", "startup"):
            index["companies"].setdefault(_name(company), []).append(rec)
        elif (
            kind == "annual_base"
            and public_link(rec.get("job_url"))
            and _amount(rec.get("lower_bound"))
            and isinstance(rec.get("currency"), str)
        ):
            index["salaries"].setdefault((_name(company), rec["job_url"]), []).append(rec)
    return index


def segment(job, *, evidence=None):
    company, src = field(job, "company"), field(job, "source").partition(":")[0].lower()
    key = market_area(work_location(job), field(job, "description"), distinguish_worldwide=True)
    kind = (
        "official"
        if src in _OFFICIAL
        else "discovery"
        if src in _DISCOVERY
        else "manual"
        if src == "manual"
        else "unknown"
    )
    tags, proofs = [], []
    evidence = evidence or {}
    for rec in evidence.get("companies", {}).get(_name(company), ()):
        tag = rec["kind"]
        tags.append(tag)
        detail = str(rec["edition"]) if tag == "fortune500" else rec["as_of"]
        proofs.append({"label": f"{TAG_LABELS[tag]} · {detail}", "url": rec["source_url"]})
    for rec in evidence.get("salaries", {}).get((_name(company), field(job, "url")), ()):
        limit = evidence.get("thresholds", {}).get(rec["currency"])
        if limit is not None and rec["lower_bound"] >= limit:
            tags.append("high_pay")
            proofs.append(
                {
                    "label": f"Annual base from {rec['currency']} "
                    f"{rec['lower_bound']:,} · {rec['as_of']}",
                    "url": rec["source_url"],
                }
            )
    if src == "ashby" and public_link(field(job, "url")):
        try:
            floor = float(field(job, "annual_base_min"))
        except ValueError:
            floor = None
        unit = field(job, "annual_base_currency")
        threshold = evidence.get("thresholds", {}).get(unit)
        if _amount(floor) and threshold and floor >= threshold:
            tags.append("high_pay")
            proofs.append(
                {
                    "label": f"Published annual base from {unit} {floor:,.0f}",
                    "url": field(job, "url"),
                }
            )
    tags = list(dict.fromkeys(tags)) or ["unclassified"]
    explicit_first = field(job, "first_published") if src == "greenhouse" else ""
    if not _valid_date(explicit_first):
        explicit_first = ""
    source_date = field(job, "posted_at")
    date_kind = (
        (
            "published"
            if src in _POSTED
            else "updated"
            if src in {"greenhouse", "himalayas"}
            else "posting estimate"
            if src == "workday"
            else "source date"
        )
        if source_date
        else ""
    )
    return {
        "market": key,
        "market_label": MARKETS[key],
        "source_kind": kind,
        "source_label": _PUBLISHERS[src][0] if src in _PUBLISHERS else SOURCE_KINDS[kind],
        "source_url": _PUBLISHERS[src][1] if src in _PUBLISHERS else "",
        "company_tag_keys": tags,
        "company_tags": [TAG_LABELS[t] for t in tags],
        "proofs": proofs,
        "first_seen": field(job, "first_seen"),
        "posted_at": (source_date if date_kind == "published" else explicit_first),
        "source_date": source_date,
        "date_kind": date_kind,
    }


def coverage(conn):
    """Different denominators. A registered board isn't proof it was polled."""
    from .discover import board_registry

    targets = _jsonfile(config.DATA_DIR / "targets" / "companies.json")
    boards = board_registry.load(config.DATA_DIR / "targets" / "ats_map.json")
    return {
        "target_names": len(
            {
                _name(r["name"])
                for r in targets
                if isinstance(r, dict) and isinstance(r.get("name"), str) and r["name"].strip()
            }
        )
        if isinstance(targets, list)
        else 0,
        "registered_boards": sum(len(v) for v in boards.values()),
        "saved_jobs": conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],
    }
