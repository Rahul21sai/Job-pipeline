"""Preview or import a private company watchlist and opening evidence into the local research inbox."""

from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import closing, contextmanager
import csv
from datetime import date, datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import stat
from urllib.parse import urlsplit
import zipfile
import zlib

from . import config, database, leads, store, vacancy_identity

WATCHLIST = "Company_Watchlist.csv"
BASE_COMPANIES = "companies.csv"
OPENINGS = "Verified_Job_Import.csv"
ALLOWED = {WATCHLIST, BASE_COMPANIES, OPENINGS}
MAX_ARCHIVE = 256 * 1024 * 1024
MAX_ENTRIES = 4096
MAX_MEMBER = leads.MAX_CSV
MAX_ROWS = 12000
MAX_PREVIEW_EXISTING = 50000
SCHEMA = """CREATE TABLE IF NOT EXISTS private_opening_evidence(
    signal_id INTEGER NOT NULL REFERENCES research_signals(id),
    role_key TEXT NOT NULL, company TEXT NOT NULL, title TEXT NOT NULL,
    posting_id TEXT NOT NULL, location TEXT NOT NULL, first_observed TEXT NOT NULL,
    last_observed TEXT NOT NULL, evidence TEXT NOT NULL,
    PRIMARY KEY(signal_id, role_key))"""
REPORT_FIELDS = (
    "employer_posted_at",
    "source_modified_at",
    "publication_date_basis",
    "role_group",
    "requirements",
    "market",
    "eligibility_review",
    "review_priority",
    "advertised_compensation",
)


class PackError(ValueError):
    """Safe message for a local report, containing no imported field values."""


def read_pack(path):
    """Read only eligible, flat members. No material is extracted or evaluated."""
    if Path(path).stat().st_size > MAX_ARCHIVE:
        raise PackError("Archive exceeds the size limit.")
    with zipfile.ZipFile(path) as z:
        entries = z.infolist()
        if len(entries) > MAX_ENTRIES:
            raise PackError("Archive has too many entries.")
        by_name = {}
        for info in entries:
            if info.filename not in ALLOWED:
                continue
            if info.filename in by_name:
                raise PackError("An import CSV appears twice in the archive.")
            by_name[info.filename] = info
        names = [
            n
            for n in (WATCHLIST if WATCHLIST in by_name else BASE_COMPANIES, OPENINGS)
            if n in by_name
        ]
        if not names:
            raise PackError("No recognised import CSV at the root of the ZIP.")
        result = {}
        for name in names:
            info = by_name[name]
            if (
                info.file_size > MAX_MEMBER
                or info.flag_bits & 1
                or stat.S_ISLNK(info.external_attr >> 16)
                or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
            ):
                raise PackError(f"Unsupported or oversized {name}.")
            with z.open(info) as stream:
                data = stream.read(MAX_MEMBER + 1)
            if len(data) != info.file_size or len(data) > MAX_MEMBER:
                raise PackError(f"Invalid size for {name}.")
            result[name] = data
        return result


def rows(payload, name, required):
    try:
        reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig"), newline=""), strict=True)
        headers = reader.fieldnames or []
        if len(headers) != len(set(headers)) or "" in headers or not required.issubset(headers):
            raise PackError(f"Invalid CSV header in {name}.")
        result = []
        for i, r in enumerate(reader, 2):
            if i > MAX_ROWS + 1 or None in r or any(v is None for v in r.values()):
                raise PackError(f"Invalid CSV row or row limit in {name} (record {i}).")
            result.append((i, r))
        return result
    except (UnicodeDecodeError, csv.Error):
        raise PackError(f"Invalid UTF-8 CSV in {name}.") from None


def text(value, limit):
    s = " ".join((value or "").split())
    if len(s) > limit or any(ord(ch) < 32 for ch in s):
        raise ValueError("Oversized or invalid text.")
    return s


def seen_time(s):
    s = (s or "").strip()
    try:
        if len(s) == 10:
            return date.fromisoformat(s).isoformat()
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            raise ValueError
        return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except (TypeError, ValueError, OverflowError):
        raise ValueError("Missing or invalid observation date.") from None


def opening_line(r):
    company = text(r.get("company"), 200)
    title = text(r.get("title"), 420)
    url = leads.clean_url(r.get("official_url"))
    if not company or not title or not url or "@" in company or title[0] in "=+-@":
        raise ValueError("Missing or invalid employer, role or URL.")
    # Reject nonpublic schemes/credentials in the shared normalizer. No network
    # request is made. Discard fragment-only tracking or token parameters.
    raw = urlsplit(r["official_url"])
    fragment = raw.fragment.strip()
    if not (
        fragment.startswith(("/jobs/", "/job/", "/careers/", "jobs/", "job/"))
        and not any(c in fragment for c in "?#&=\\")
        and len(fragment) < 450
    ):
        fragment = ""
    seen = seen_time(r.get("source_seen_at"))
    pid = text(
        next(
            (
                r.get(k)
                for k in ("requisition_or_posting_id", "posting_id", "req_id", "requisition_id")
                if r.get(k)
            ),
            "",
        ),
        200,
    )
    loc = text(r.get("location"), 1200)
    evidence = {k: text(r.get(k), 3000) for k in REPORT_FIELDS if r.get(k)}
    original_posting = vacancy_identity.public_alias_url(r["official_url"])
    if original_posting and original_posting == url:
        evidence["official_identity_intact"] = True
    evidence.update(vacancy_identity.imported_link_evidence(r["official_url"], r.get("application_url"), pid))
    if fragment:
        evidence["job_fragment"] = fragment
    parts = (company, title, pid, fragment, loc if not pid else "")
    key = hashlib.sha256(
        json.dumps([x.casefold() for x in parts], ensure_ascii=False).encode()
    ).hexdigest()
    return url, key, company, title, pid, loc, seen, evidence


def prepare(conn):
    leads.prepare(conn)
    conn.execute(SCHEMA)


def parse_openings(data):
    if len(data) > MAX_MEMBER:
        raise PackError("Opening CSV exceeds the size limit.")
    return rows(data, OPENINGS, {"company", "title", "official_url", "source_seen_at"})


def opening_rows(conn, parsed):
    prepare(conn)
    by_page = defaultdict(list)
    result = {
        "added": 0,
        "existing": 0,
        "updated": 0,
        "skipped": 0,
        "shared_pages": 0,
        "shared_page_csv_records": [],
        "invalid_csv_records": [],
    }
    for i, r in parsed:
        try:
            entry = opening_line(r)
        except ValueError:
            result["skipped"] += 1
            if len(result["invalid_csv_records"]) < 20:
                result["invalid_csv_records"].append(i)
            continue
        by_page[entry[0]].append((i, entry))
    for url, records in by_page.items():
        _, (_, _, company, title, _, _, _, evidence) = records[0]
        label = "Imported opening · recheck employer"
        raw_posted = evidence.get("employer_posted_at", "")
        try:
            published = date.fromisoformat(raw_posted[:10]).isoformat()
        except ValueError:
            published = None
        leads.add_signal(
            conn,
            kind="opening",
            title=title,
            url=url,
            company=company,
            source=label,
            published=published,
        )
        signal = conn.execute(
            "SELECT id,source,kind FROM research_signals WHERE url=?", (url,)
        ).fetchone()
        for _, (_, key, company, title, pid, loc, seen, evidence) in records:
            existing = conn.execute(
                "SELECT first_observed,last_observed,evidence,location FROM private_opening_evidence "
                "WHERE signal_id=? AND role_key=?",
                (signal["id"], key),
            ).fetchone()
            encoded = json.dumps(evidence, ensure_ascii=False, sort_keys=True)
            if existing is None:
                conn.execute(
                    "INSERT INTO private_opening_evidence VALUES(?,?,?,?,?,?,?,?,?)",
                    (signal["id"], key, company, title, pid, loc, seen, seen, encoded),
                )
                result["added"] += 1
            else:
                first = min(existing["first_observed"], seen)
                last = max(existing["last_observed"], seen)
                # Repeating an older pack must not revert fresher evidence.
                previous = json.loads(existing["evidence"])
                newest = evidence if seen > existing["last_observed"] else previous
                detail = json.dumps(vacancy_identity.preserve_link_evidence(previous, evidence, newest),
                                    ensure_ascii=False, sort_keys=True)
                location = loc if seen > existing["last_observed"] else existing["location"]
                if (first, last, detail, location) != tuple(existing):
                    conn.execute(
                        "UPDATE private_opening_evidence SET first_observed=?,last_observed=?,evidence=?,location=? "
                        "WHERE signal_id=? AND role_key=?",
                        (first, last, detail, location, signal["id"], key),
                    )
                    result["updated"] += 1
                else:
                    result["existing"] += 1
        n = conn.execute(
            "SELECT count(*) FROM private_opening_evidence WHERE signal_id=?", (signal["id"],)
        ).fetchone()[0]
        if n > 1:
            result["shared_pages"] += 1
            if len(result["shared_page_csv_records"]) < 20:
                result["shared_page_csv_records"].append([i for i, _ in records][:20])
            # Preserve an independently saved link's title and review state.
            if signal["kind"] == "opening" and signal["source"] == label:
                conn.execute(
                    "UPDATE research_signals SET title=?,published=NULL WHERE id=?",
                    (f"{n} opening records on this page", signal["id"]),
                )
    return result


def evidence_for(conn, signal_rows):
    """Attach bounded, fact-only summaries to the research page's existing result rows."""
    result = defaultdict(list)
    if not signal_rows or "private_opening_evidence" not in tables(conn):
        return result
    ids = [r["id"] for r in signal_rows]
    marks = ",".join("?" for _ in ids)
    for row in conn.execute(
        f"SELECT * FROM private_opening_evidence WHERE signal_id IN ({marks}) "
        "ORDER BY signal_id,title,posting_id,location",
        ids,
    ):
        details = json.loads(row["evidence"])
        result[row["signal_id"]].append(
            {
                "company": row["company"],
                "title": row["title"],
                "posting_id": row["posting_id"],
                "location": row["location"],
                "source_seen_at": row["last_observed"],
                "first_observed": row["first_observed"],
                **details,
            }
        )
    return result


def tables(conn, db="main"):
    return {r[0] for r in conn.execute(f"SELECT name FROM {db}.sqlite_master WHERE type='table'")}


@contextmanager
def connection(db, commit, *, company_keys=(), opening_urls=()):
    if commit:
        with store.session(db) as c:
            c.execute("BEGIN IMMEDIATE")
            prepare(c)
            yield c
        return
    # Preview duplicates against only the existing research rows. This never
    # initializes a missing database or copies resumes, messages or applications.
    with closing(sqlite3.connect(":memory:", uri=True)) as c:
        c.row_factory = sqlite3.Row
        prepare(c)
        if database.hosted():
            _copy_hosted_preview(c, db, company_keys, opening_urls)
        elif db.is_file():
            c.execute("ATTACH DATABASE ? AS prior", (db.resolve().as_uri() + "?mode=ro",))
            old = tables(c, "prior")
            c.execute("BEGIN")
            for t in ("research_employers", "research_signals", "private_opening_evidence"):
                if t in old:
                    cols = ",".join(x[1] for x in c.execute(f"PRAGMA main.table_info({t})"))
                    c.execute(f"INSERT INTO main.{t}({cols}) SELECT {cols} FROM prior.{t}")
            c.commit()
            c.execute("DETACH DATABASE prior")
        yield c


def _copy_hosted_preview(target, db, company_keys, opening_urls):
    """Read only matching research rows, never a remote database/file snapshot.

    The in-memory tables let the ordinary import code compute the exact proposed
    updates without touching the remote database. They exclude unrelated research
    rows, credentials, documents, applications and messages. A read failure aborts
    the preview rather than presenting existing records as new.
    """
    with closing(database.connect(db, read_only=True, must_exist=True, timeout=10)) as prior:
        prior.row_factory = sqlite3.Row
        prior.execute("BEGIN")
        old = tables(prior)
        scopes = (
            ("research_employers", "name_key IN (SELECT value FROM json_each(?))", company_keys),
            ("research_signals", "url IN (SELECT value FROM json_each(?))", opening_urls),
            ("private_opening_evidence", "signal_id IN (SELECT id FROM research_signals "
             "WHERE url IN (SELECT value FROM json_each(?)))", opening_urls),
        )
        copied = 0
        for table, condition, values in scopes:
            if not values or table not in old:
                continue
            if table == "private_opening_evidence" and "research_signals" not in old:
                raise PackError("Opening evidence is inconsistent. Repair workspace storage before previewing this ZIP.")
            columns = ",".join(row[1] for row in target.execute(f"PRAGMA table_info({table})"))
            selected = prior.execute(f"SELECT {columns} FROM {table} WHERE {condition}",
                                     (json.dumps(sorted(values)),))
            marks = ",".join("?" for _ in selected.description)
            while batch := selected.fetchmany(500):
                copied += len(batch)
                if copied > MAX_PREVIEW_EXISTING:
                    raise PackError("This preview matches too much existing research. Split the ZIP into smaller batches.")
                target.executemany(f"INSERT INTO {table}({columns}) VALUES({marks})",
                                   [tuple(row) for row in batch])
        prior.rollback()


def _preview_scope(company_input, opening_input):
    company_keys = set()
    for _, row in company_input or ():
        name = " ".join((row.get("company") or "").split())
        if name and len(name) <= 200 and "@" not in name and name[0] not in "=+-@":
            company_keys.add(name.casefold())
    opening_urls = set()
    for _, row in opening_input or ():
        try:
            opening_urls.add(opening_line(row)[0])
        except ValueError:
            continue
    return company_keys, opening_urls


def import_pack(path, *, db=None, commit=False):
    contents = read_pack(path)
    company = next((n for n in (WATCHLIST, BASE_COMPANIES) if n in contents), None)
    company_input = rows(contents[company], company, {"company"}) if company else None
    opening_input = parse_openings(contents[OPENINGS]) if OPENINGS in contents else None
    company_keys, opening_urls = _preview_scope(company_input, opening_input)
    with connection(Path(db or config.DB_PATH), commit,
                    company_keys=company_keys, opening_urls=opening_urls) as conn:
        output = {"mode": "committed" if commit else "preview", "selected_files": list(contents)}
        if company:
            output["companies"] = leads.import_companies(conn, contents[company])
        if opening_input is not None:
            output["opening_evidence"] = opening_rows(conn, opening_input)
        return output


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("zip", type=Path)
    p.add_argument(
        "--commit", action="store_true", help="Write the previewed research records locally"
    )
    p.add_argument("--db", type=Path, help="Override the existing local Job Finder database path")
    args = p.parse_args(argv)
    try:
        report = import_pack(args.zip, db=args.db, commit=args.commit)
    except PackError as e:
        # Pack validation messages contain static schema names/row numbers only.
        print(json.dumps({"error": str(e)}))
        return 2
    except (
        OSError,
        ValueError,
        EOFError,
        RuntimeError,
        sqlite3.DatabaseError,
        zipfile.BadZipFile,
        zlib.error,
    ):
        print(
            json.dumps(
                {"error": "Could not read the archive or local database. No import was completed."}
            )
        )
        return 2
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
