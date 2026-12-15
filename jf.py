#!/usr/bin/env python3
"""jf — RoleTrail: discover jobs and produce tailored, ATS-ready resumes.

  jf doctor                        check the environment
  jf find                          search configured sources, score, gate, store
  jf regate                        re-gate stored jobs after a rule change
  jf daily [--send]                the whole morning, unattended: scan+gate+push
  jf eligible                      requisitions you actually qualify for
  jf digest [--send]               the daily brief, optionally to Telegram
  jf referrals <job-id>            named humans tied to that requisition
  jf tailor --jd jds/x.txt ...     tailor + compile + inject metadata
  jf apply <job-id>                prepare a résumé, optionally log an actual submission
  jf respond <app-id> <kind>       record knockout | human | silence
  jf batch --jobs jobs.json        many companies in one run
  jf pipeline [--by-channel]       what was sent where, and what came back
  jf serve                         local web UI
  jf ica-models / jf ica-probe     ICA gateway checks
  jf boards                        probe configured ATS board tokens
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

# The Windows console defaults to cp1252, which raises on any non-Latin-1
# character. Job descriptions and company names ("L'Oréal") routinely contain
# them, so force UTF-8 and degrade rather than crash.
for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

from jobfinder import (compiler, config, eligibility, guards, market,  # noqa: E402
                       llm, notify, referrals, report, scoring, store, tailor)
from jobfinder.discover import base as discover_base  # noqa: E402
from jobfinder.discover.details import DetailFetcher, saved_description  # noqa: E402
from jobfinder.discover import manual  # noqa: E402
from jobfinder.coverage import legacy_sources as run_sources  # noqa: E402
from jobfinder.profile import load_profile, search_preferences_path, search_settings  # noqa: E402


# ── the eligibility gate ─────────────────────────────────────────────────────


def _build_classifier():
    """The bounded classifier for the gate, or None when no key is configured.

    Deliberately does no validation of the reply: eligibility.assess owns the
    closed-enum rule and turns anything unexpected into UNKNOWN. Two owners of
    that rule would eventually disagree.

    retries=1 because a classification is worth one attempt - the fallback is
    `needs_eyeball`, which is a correct answer, not a failure.
    """
    ok, message = llm.check_key(config.DEFAULT_PROVIDER)
    if not ok:
        return None, message

    # Circuit breaker. check_key only proves a key is *present*; a present key
    # the gateway does not recognise fails every single call. Without this, one
    # sweep made one failing request per candidate - 181 consecutive 401s
    # against a work gateway - to learn what the first one already said. After
    # the first credential failure the classifier stops calling and raises at
    # once; eligibility.assess turns that into UNKNOWN, so every row still lands
    # correctly in needs_eyeball.
    tripped: dict[str, str] = {}

    def classify(block: str) -> str:
        if tripped:
            raise llm.LLMError(tripped["why"])
        try:
            return llm.call_llm(
                "You are a precise classifier. Reply with one token and nothing "
                "else.",
                eligibility.CLASSIFY_PROMPT.format(block=block),
                max_tokens=config.CLASSIFY_MAX_TOKENS,
                model=config.CLASSIFY_MODEL or None,
                retries=1,
            )
        except llm.LLMError as exc:
            if (isinstance(exc, llm.CredentialRejected)
                    or llm.looks_like_auth_error(str(exc))):
                tripped["why"] = (f"classifier disabled for this run after a "
                                  f"credential failure: {exc}")
            raise

    classify.tripped = tripped            # visible to callers and tests
    model = config.CLASSIFY_MODEL or "provider default"
    return classify, f"classifier ready ({model})"


def _gate(postings, profile, *, classify=None, fetch_jds=True, verbose=True):
    """Assess every posting and return {bucket: [(posting, Eligibility)]}.

    Ordered so the cheap checks come first and the expensive ones only run on
    survivors. Title proximity and location are free and reject ~99% of a raw
    sweep, so an HTTP round trip for the JD and a token spend on classification
    are only ever paid for a candidate that has already cleared them.
    """
    today = date.today().isoformat()
    out = {b: [] for b in eligibility.BUCKETS}
    descriptions = DetailFetcher()
    fetched = classified = detail_errors = 0

    for posting in postings:
        summary = getattr(posting, "description_is_summary", False)
        evidence = replace(posting, description="") if summary else posting
        verdict = eligibility.assess(evidence, profile, config.ELIGIBILITY, today=today)

        # A needs_eyeball verdict on a posting with no description is the common
        # case, not the edge case: Greenhouse boards are fetched without
        # ?content=true on purpose, so most rows arrive title-only. Those are
        # exactly the rows worth spending a request on.
        if (fetch_jds and verdict.bucket == "needs_eyeball" and posting.url
                and not (evidence.description or "").strip()):
            try:
                description, location = descriptions.fetch(posting)
            except Exception:       # noqa: BLE001 - a dead link is not fatal
                detail_errors += 1
            else:
                if description:
                    posting.description = description
                    posting.description_is_summary = False
                    fetched += 1
                if location:
                    posting.location = location
                    evidence.location = location
                if description:
                    evidence = posting
                if description or location:
                    verdict = eligibility.assess(evidence, profile, config.ELIGIBILITY,
                                                 today=today)

        # Only now, with a description in hand and the free checks passed, is a
        # token spend justified.
        if verdict.bucket == "needs_eyeball" and classify is not None and evidence.description:
            verdict = eligibility.assess(evidence, profile, config.ELIGIBILITY,
                                         today=today, classify=classify)
            classified += 1

        out[verdict.bucket].append((posting, verdict))

    if verbose and (fetched or classified or detail_errors):
        print(f"  gate: fetched {fetched} description(s), "
              f"{detail_errors} detail request(s) failed, classified {classified}")
    return out


# ── doctor ───────────────────────────────────────────────────────────────────
def _explain_gateway_error(text: str) -> str:
    """Plain meaning of the ICA gateway's three credential errors.

    Measured against the live gateway; they are three different problems with
    three different fixes, and the raw bodies do not make that obvious.
    "Unknown" in particular reads like "expired" and is not: an expired key is a
    key the gateway recognises, an unknown one is a string it never issued.
    """
    lowered = text.lower()
    if "unknown icakey" in lowered:
        return ("The gateway has no record of this key. It is not expired - it "
                "is not a key\n          this gateway issued. Copy it again from "
                "ICA -> Settings -> API Keys ->\n          ICA APIs, on the same "
                f"host as ICA_BASE_URL ({config.PROVIDERS['ica']['base_url']}).")
    if "developer api key has expired" in lowered:
        return ("The key has aged out. To regenerate the expired key, go to ICA -> "
                "Settings -> API Keys.")
    if "invalid icakey" in lowered:
        return "The key is empty or malformed - check .env for a truncated paste."
    return ""


def cmd_doctor(args) -> int:
    print()
    report.hr("=")
    print("  ROLETRAIL - ENVIRONMENT CHECK")
    report.hr("=")
    problems: list[str] = []

    print(f"  python        {sys.version.split()[0]}")

    print("\n  dependencies")
    for package, needed_for in (
        ("anthropic", "Anthropic provider"),
        ("pypdf", "PDF metadata and page count"),
        ("requests", "job sources, Groq/OpenAI/ICA providers"),
        ("dotenv", ".env loading"),
        ("yaml", "profile.yml import"),
    ):
        try:
            __import__(package)
            print(f"    ok    {package}")
        except ImportError:
            print(f"    MISS  {package}  (needed for {needed_for})")
            problems.append(f"pip install -r requirements.txt  # {package}")

    print("\n  llm providers")
    for name in config.PROVIDERS:
        ok, message = llm.check_key(name)
        marker = "ok  " if ok else "--  "
        default = "  <- default" if name == config.DEFAULT_PROVIDER else ""
        print(f"    {marker}  {name:<10} {message}{default}")
    ok_default, message_default = llm.check_key(config.DEFAULT_PROVIDER)
    if not ok_default:
        problems.append(f"default provider {config.DEFAULT_PROVIDER}: "
                        f"{message_default}")
    elif args.ping:
        # check_key() only confirms a key is *present* and plausibly shaped. It
        # cannot see an expired one — ICA developer keys do expire, so a setup
        # that worked last month fails with the wiring completely intact. This
        # spends one ~16-token call to find out for certain.
        print(f"    ..    pinging {config.DEFAULT_PROVIDER} "
              f"(one tiny live call)...")
        try:
            answer = llm.call_llm("Reply with the single word OK.", "Say OK.",
                                  max_tokens=16, retries=1)
            if answer.strip().rstrip(".!").casefold() != "ok":
                raise llm.LLMError("The provider did not return the expected confirmation.")
            print("    ok    credential works")
        except llm.GatewayThrottled:
            print("    WAIT  gateway throttling. No credential rejection reported.")
            problems.append("try --ping later when the rate limit clears")
        except llm.LLMError as exc:
            meaning = _explain_gateway_error(str(exc))
            if isinstance(exc, llm.CredentialRejected) or meaning:
                print("    FAIL  credential rejected or access denied")
                if meaning:
                    print(f"          {meaning}")
                problems.append(f"check {config.DEFAULT_PROVIDER} credentials and permissions")
            else:
                print("    FAIL  could not verify the credential")
                problems.append("check the provider connection and configuration")
    else:
        print("    ..    add --ping to verify the key with one live call "
              "(catches expired keys)")

    if config.ENV_OVERRIDDEN:
        # Not a failure, but it is the situation that makes a fresh key look
        # broken, so it is said out loud rather than resolved silently.
        print(f"    ..    .env overrode a different value already in your OS "
              f"environment for: {', '.join(config.ENV_OVERRIDDEN)}")
        print("          .env wins, so the value you wrote there is the one in "
              "use. The OS copy\n          was left in place, in case another "
              "tool on this machine reads it.")

    print("\n  latex engine")
    engine = compiler.find_engine()
    if engine:
        print(f"    ok    {engine.label}")
        if engine.first_run:
            print("          first run will download the TeX package bundle")
    else:
        print("    MISS  no pdflatex or tectonic found")
        if args.install_engine:
            try:
                engine = compiler.provision_tectonic(consent=True)
                print(f"    ok    {engine.label}")
            except Exception as exc:  # noqa: BLE001
                print(f"    FAIL  {exc}")
                problems.append("LaTeX engine could not be installed")
        else:
            print("          run `python jf.py doctor --install-engine` to fetch")
            print("          tectonic, or use --skip-compile and Overleaf")
            problems.append("no LaTeX engine (or always pass --skip-compile)")

    print("\n  master resume")
    profile = None
    try:
        profile = load_profile(args.resume, args.author)
        tex = profile.master_tex
        budgets = profile.section_budgets
        print(f"    ok    {profile.master_tex_path}")
        print(f"          {len(tex)} chars, {len(budgets)} sections, "
              f"{len(profile.skills)} skills")
        for name, budget in budgets.items():
            print(f"          {name:<42} {budget:>5} chars")
        unbalanced = guards.latex.unbalanced_environments(tex)
        if unbalanced:
            print(f"    FAIL  unbalanced LaTeX: {unbalanced}")
            problems.append("master resume has unbalanced environments")
    except Exception as exc:  # noqa: BLE001
        print(f"    FAIL  {exc}")
        problems.append(str(exc))

    print("\n  other masters available")
    for path in sorted(config.MASTER_DIR.glob("*.tex")):
        print(f"    --    {path.name}")

    print("\n  profile sources")
    if profile:
        for source in profile.sources:
            print(f"    ok    {source}")
        if not profile.sources:
            print("    --    none found; using built-in defaults")

    print("\n  storage")
    try:
        with store.session() as conn:
            jobs = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
            apps = conn.execute(
                "SELECT COUNT(*) FROM applications").fetchone()[0]
        print(f"    ok    {config.DB_PATH}  ({jobs} jobs, {apps} applications)")
    except Exception as exc:  # noqa: BLE001
        print(f"    FAIL  {exc}")
        problems.append(f"database unusable: {exc}")

    print("\n  job sources")
    from jobfinder.discover import adzuna
    print(f"    {'ok  ' if adzuna.configured() else '--  '}  adzuna "
          f"({'configured' if adzuna.configured() else 'ADZUNA_APP_ID/KEY not set'})")
    for label, tokens in (("greenhouse", config.GREENHOUSE_BOARDS),
                          ("lever", config.LEVER_BOARDS),
                          ("ashby", config.ASHBY_BOARDS),
                          ("rss", config.RSS_FEEDS)):
        print(f"    {'ok  ' if tokens else '--  '}  {label} "
              f"({len(tokens)} configured)")

    report.hr("=")
    if problems:
        print(f"  {len(problems)} thing(s) need attention:")
        for problem in problems:
            print(f"    - {problem}")
        report.hr("=")
        print()
        return 1
    print("  all checks passed")
    report.hr("=")
    print()
    return 0


# ── tailor ───────────────────────────────────────────────────────────────────
def _run_tailor(profile, jd, company, role, args) -> tailor.TailorResult:
    return tailor.run(
        profile, jd, company, role,
        output_dir=args.output,
        provider=args.provider,
        skip_compile=args.skip_compile,
        allow_new_claims=args.allow_new_claims,
        install_engine=getattr(args, "install_engine", False),
    )


def _persist(result, job_id=None, outcome="prepared", channel=None) -> int:
    """Record the application.

    `applied_at` is stamped only when the outcome is actually 'applied'. The
    response-latency diagnostic measures applied_at -> first_response_at, so
    stamping a 'prepared' row would invent a submission that never happened and
    then report it as ghosted. A prepared row is a PDF on disk, nothing more.
    """
    stamp = store.now() if outcome == "applied" else None
    with store.session() as conn:
        if job_id is not None:
            conn.execute("BEGIN IMMEDIATE")
            _check_apply(conn, job_id)
            store.set_job_status(conn, job_id, outcome)
        return store.record_application(
            conn, job_id=job_id, company=result.company, role=result.role,
            pdf_path=result.pdf_path, tex_path=result.tex_path,
            subject=result.subject, keywords=result.keywords,
            ats_coverage=result.coverage, page_count=result.page_count,
            guard_report=result.guard_report, provider=result.provider,
            model=result.model, input_tokens=result.input_tokens,
            output_tokens=result.output_tokens, outcome=outcome,
            applied_at=stamp, channel=channel,
            resume_version=Path(result.tex_path).name if result.tex_path else None,
        )


def _card(profile, result) -> None:
    report.summary_card(
        author=profile.author, company=result.company, role=result.role,
        subject=result.subject, keywords=result.keywords,
        changes=result.changes_summary, pdf_path=result.pdf_path,
        tex_path=result.tex_path, meta_path=result.meta_path,
        coverage=result.coverage, missing_keywords=result.missing_keywords,
        guard_results=result.guard_results, provider=result.provider,
        model=result.model,
        tokens=(result.input_tokens, result.output_tokens),
    )


def cmd_tailor(args) -> int:
    profile = load_profile(args.resume, args.author)
    jd = manual.read_jd(args.jd, args.jd_text, args.jd_url)
    print(f"\n> Tailoring for {args.role} at {args.company}")
    print(f"  JD: {len(jd)} chars (~{llm.estimate_tokens(jd)} tokens)")

    try:
        result = _run_tailor(profile, jd, args.company, args.role, args)
    except tailor.TailorAborted as exc:
        print(f"\n  ABORTED: {exc}\n")
        return 2
    except compiler.CompileError as exc:
        print(f"\n  COMPILE FAILED: {exc}\n")
        if exc.log_tail:
            print("  last log lines:")
            for line in exc.log_tail.splitlines()[-25:]:
                print(f"    {line}")
        print()
        return 3

    _persist(result)
    _card(profile, result)
    return 0


# ── find ─────────────────────────────────────────────────────────────────────
class Sweep(NamedTuple):
    """The outcome of one sweep. `postings` is deduped and fit-sorted."""
    postings: list
    notes: list
    new_count: int
    buckets: dict
    found_count: int = 0
    job_ids: dict[int, int] | None = None


def _sweep(profile, *, classify=True, fetch_jds=True, verbose=True,
           source_runner=None, write_guard=None, write_batch_size=None) -> Sweep:
    """Fetch every source, score, dedupe, store, gate, then persist the verdicts.

    Extracted from cmd_find so `jf daily` runs *this* sweep rather than a second
    implementation of it. Two sweeps would drift, and the one that drifted would
    be the unattended one nobody is watching.

    Printing lives here too, because every line of it is equally useful in both
    callers — the per-source notes are the only record of a board that died.
    Hosted callers can fence short write batches with a persistent lease;
    local callers retain the original two-transaction behavior.
    """
    if write_batch_size is not None and (type(write_batch_size) is not int or write_batch_size < 1):
        raise ValueError("write_batch_size must be a positive integer")

    def batches(rows):
        if write_batch_size is None:
            yield rows
            return
        for start in range(0, len(rows), write_batch_size):
            yield rows[start:start + write_batch_size]

    if verbose:
        print(f"\n> Searching for {len(profile.target_titles)} target titles "
              f"near {', '.join(profile.locations[:3])}")

    # A hosted request supplies a small, explicit board scope. The local CLI
    # keeps its full configured discovery runner and existing behavior.
    postings, notes = (source_runner or run_sources)(profile, config)
    if verbose:
        for note in notes:
            print(f"  {note}")

    catalog_postings = [p for p in postings if p.title and p.company]
    postings = [p for p in catalog_postings if not p.catalog_only]
    for posting in postings:
        posting.fit_score, posting.fit_reasons = scoring.fit_score(
            posting, profile)

    from jobfinder.discover.base import dedupe
    deduped = dedupe(postings)
    deduped.sort(key=lambda p: -(p.fit_score or 0))

    if verbose:
        print(f"\n  {len(postings)} fetched, {len(deduped)} unique after dedup")

    new_count = 0
    gate_inputs = {}
    job_ids = {}
    gate_postings = []
    personal_fingerprints = set()
    batched = write_batch_size is not None

    def save_jobs(conn, batch):
        staged = []
        for posting in batch:
            saved, prior = store.save_discovered_job(conn, posting)
            # Keep the evidence for the later concurrency check, not two
            # complete SQLite rows and duplicate long descriptions per job.
            current = {key: saved[key] for key in (*store.ELIGIBILITY_FIELDS, "id", "last_seen", "fingerprint")}
            if current["description"] == posting.description:
                current["description"] = posting.description
            previous = (prior["eligibility"], prior["assessed_at"]) if prior is not None else None
            staged.append((posting, current, previous))
        if not batched:
            store.save_market_catalog(conn, catalog_postings,
                                      personal_fingerprints={r["fingerprint"] for _, r, _ in staged})
        return staged

    def save_sources(conn, batch):
        store._remember_posting_sources(conn, batch, store.now())

    def save_catalog(conn, batch):
        store.save_market_catalog(conn, batch, personal_fingerprints=personal_fingerprints)

    with store.discovery_writer(batched=batched, guard=write_guard) as write:
        for batch in batches(deduped):
            # Never count rolled-back inserts or keep stale IDs across retries.
            for posting, saved, prior in write(save_jobs, batch):
                personal_fingerprints.add(saved["fingerprint"])
                new_count += int(prior is None)
                job_ids[id(posting)] = saved["id"]
                if posting.source != saved["source"]:
                    # An aggregator echo cannot replace authoritative evidence.
                    continue
                evidence = replace(posting, description=saved["description"] or "",
                                   description_is_summary=bool(saved["description_is_summary"]),
                                   location=saved["location"] or "", url=saved["url"] or "")
                gate_postings.append(evidence)
                gate_inputs[id(evidence)] = saved, prior
        if batched:
            catalog_unique = dedupe(catalog_postings)
            if len(catalog_unique) != len(catalog_postings):
                # Deduplicate across batches while retaining every source URL.
                for batch in batches(catalog_postings):
                    write(save_sources, batch)
            for batch in batches(catalog_unique):
                write(save_catalog, batch)
    if verbose:
        print(f"  {new_count} new, {len(deduped) - new_count} already known")

    # ── the gate ────────────────────────────────────────────────────────────
    # Requisition scarcity at this level is the binding constraint, not the size
    # of the sweep. Fit score ranks; the gate decides what is actually reachable.
    classifier, classify_note = _build_classifier() if classify else (None, "")
    if classifier is None and classify and verbose:
        print(f"  gate: no classifier — {classify_note}")
        print("        rows with no stated years will land in needs_eyeball")
    buckets = _gate(gate_postings, profile,
                    classify=classifier if classify else None,
                    fetch_jds=fetch_jds, verbose=verbose)

    # Persisted *before* anyone is notified, so a failed send loses nothing.
    entries = [(bucket, posting, verdict) for bucket, values in buckets.items()
               for posting, verdict in values]
    def save_verdicts(conn, batch):
        scores = []
        for bucket, posting, verdict in batch:
            saved, prior = gate_inputs[id(posting)]
            jid = saved["id"]
            current = store.get_job(conn, jid)
            if (current is None or current["last_seen"] != saved["last_seen"]
                    or store.eligibility_evidence(current) != store.eligibility_evidence(saved)):
                continue
            if (posting.description != saved["description"]
                    or posting.description_is_summary != saved["description_is_summary"]
                    or posting.location != saved["location"]):
                # A changed location may affect a legacy key. Use the saved ID.
                store.set_job_details(conn, jid, posting.description, posting.location,
                                      summary=posting.description_is_summary)
                score, reasons = scoring.fit_score(posting, profile)
                store.set_fit_score(conn, jid, score, reasons)
                scores.append((posting, score, reasons))
            prior_assessment = prior[1] if prior and prior[0] == bucket else None
            store.set_eligibility(conn, jid, bucket, verdict.reasons, assessed_at=prior_assessment)
        return scores

    with store.discovery_writer(batched=batched, guard=write_guard) as write:
        for batch in batches(entries):
            for posting, score, reasons in write(save_verdicts, batch):
                posting.fit_score, posting.fit_reasons = score, reasons

    if verbose:
        print(f"  gate: {len(buckets['eligible'])} eligible, "
              f"{len(buckets['needs_eyeball'])} needs-eyeball, "
              f"{len(buckets['rejected'])} rejected\n")

    return Sweep(deduped, notes, new_count, buckets, len(postings), job_ids)


class Regate(NamedTuple):
    before: dict
    after: dict
    moved: list
    skipped: int


class ScanInProgress(RuntimeError):
    pass


def regate_stored(profile, *, classify=None, fetch_jds=False, verbose=False,
                  require_idle=False) -> Regate:
    """Re-score and re-gate every stored requisition. No sweep; offline by default.

    Stored verdicts do not follow a rule change on their own. This project
    changed the rules four times in one week - the QA-steering fix, the
    duration-span fix, the dict-vs-getattr config fix, the "or equivalent" fix -
    and each time the database kept showing the old verdicts until a hand-
    written script re-ran the gate. A nine-minute network sweep is the wrong
    tool for re-reading data already on disk.

    Honours the same rule the sweep does: a verdict whose bucket did not move is
    NOT re-stamped, because newly_eligible reads that stamp to decide what is
    news, and re-stamping would re-alert every eligible row next morning. Its
    reasons are still refreshed, since a right verdict with a wrong explanation
    is still a wrong thing shown to a person.
    """
    query = (
        "SELECT id, source, company, title, location, url, description, posted_at, "
        "workplace_type, employment_type, description_is_summary, eligibility, assessed_at, last_seen "
        f"FROM jobs WHERE {store.active_job_sql()}"
    )
    with store.session() as conn:
        rows = conn.execute(query).fetchall()

    before = {b: 0 for b in (*eligibility.BUCKETS, None)}
    after = {b: 0 for b in eligibility.BUCKETS}
    if not rows:
        return Regate(before, after, [], 0)

    postings, by_obj = [], {}
    for row in rows:
        posting = discover_base.JobPosting(
            source=row["source"], company=row["company"], title=row["title"],
            location=row["location"] or "", url=row["url"] or "",
            description=row["description"] or "",
            description_is_summary=bool(row["description_is_summary"]),
            posted_at=row["posted_at"] or "", workplace_type=row["workplace_type"] or "",
            employment_type=row["employment_type"] or "")
        posting.fit_score, posting.fit_reasons = scoring.fit_score(
            posting, profile)
        postings.append(posting)
        by_obj[id(posting)] = row

    if verbose:
        print(f"\n> Re-gating {len(rows):,} stored requisitions "
              f"({'with' if classify else 'without'} the classifier, "
              f"{'fetching' if fetch_jds else 'not fetching'} missing JDs)")
    buckets = _gate(postings, profile, classify=classify, fetch_jds=fetch_jds, verbose=verbose)

    moved = []
    skipped = 0
    with store.session() as conn:
        if require_idle:
            from jobfinder import workbench

            workbench.prepare(conn)
        conn.execute("BEGIN IMMEDIATE")
        if require_idle and workbench.scan_active(conn):
            raise ScanInProgress
        current = {row["id"]: row for row in conn.execute(query)}
        for bucket, entries in buckets.items():
            for posting, verdict in entries:
                row = by_obj[id(posting)]
                if current.get(row["id"]) != row:
                    skipped += 1
                    continue
                before[row["eligibility"]] = before.get(row["eligibility"], 0) + 1
                after[bucket] += 1
                store.set_fit_score(conn, row["id"], posting.fit_score,
                                    posting.fit_reasons)
                if (posting.description != (row["description"] or "")
                        or posting.location != (row["location"] or "")
                        or posting.description_is_summary != bool(row["description_is_summary"])):
                    # The stored row already carries its identity and timestamps.
                    store.set_job_details(conn, row["id"], posting.description, posting.location,
                                          summary=posting.description_is_summary)
                if row["eligibility"] == bucket and row["assessed_at"]:
                    store.refresh_reasons(conn, row["id"], verdict.reasons)
                else:
                    store.set_eligibility(conn, row["id"], bucket,
                                          verdict.reasons)
                    moved.append((row["eligibility"], bucket, posting))
    return Regate(before, after, moved, skipped)


def cmd_regate(args) -> int:
    profile = load_profile(args.resume, args.author)
    classifier = None
    if args.classify:
        classifier, note = _build_classifier()
        print(f"  classifier: {note}")
    before, counts, moved, skipped = regate_stored(
        profile, classify=classifier, fetch_jds=args.fetch_jds, verbose=True
    )
    if not any(counts.values()) and not skipped:
        print("\n  nothing stored yet - run `jf find` first.\n")
        return 0

    print()
    for bucket in eligibility.BUCKETS:
        after = counts[bucket]
        delta = after - before.get(bucket, 0)
        sign = f"{delta:+d}" if delta else "no change"
        print(f"  {bucket:<14} {before.get(bucket, 0):>6,} -> {after:>6,}   "
              f"({sign})")
    if before.get(None):
        print(f"  {'(ungated)':<14} {before[None]:>6,} -> {0:>6,}")
    if skipped:
        print(f"  {skipped:,} job(s) changed during the recheck and were skipped.")

    for label, test in (("Now eligible", lambda a, b: b == "eligible"),
                        ("No longer eligible",
                         lambda a, b: a == "eligible" and b != "eligible")):
        hits = [(a, b, p) for a, b, p in moved if test(a, b)]
        if hits:
            print(f"\n  {label}: {len(hits)}")
            for old, new, posting in sorted(
                    hits, key=lambda h: -(h[2].fit_score or 0))[:args.limit]:
                print(f"    {posting.fit_score or 0:>4.0f}  "
                      f"{posting.company[:18]:<18} {posting.title[:46]:<46} "
                      f"{old or 'ungated'} -> {new}")
    tripped = getattr(classifier, "tripped", None)
    if tripped:
        print(f"\n  NOTE: {tripped['why'][:160]}")
    print()
    return 0


def cmd_find(args) -> int:
    profile = load_profile(args.resume, args.author)
    sweep = _sweep(profile, classify=not args.no_classify,
                   fetch_jds=not args.no_fetch_jds)
    deduped, buckets = sweep.postings, sweep.buckets

    if buckets["eligible"] or buckets["needs_eyeball"]:
        print("  next: python jf.py eligible     (or `jf digest`)\n")

    shown = [p for p in deduped if (p.fit_score or 0) >= args.min_score
             and eligibility.matches_target_title(p.title, profile)]
    shown = shown[: args.limit]
    if not shown:
        print(f"  nothing scored at or above {args.min_score}\n")
        return 0

    with store.session() as conn:
        rows = []
        for posting in shown:
            record = store.get_job(conn, (sweep.job_ids or {}).get(id(posting)))
            rows.append({
                "id": record["id"] if record else "-",
                "score": f"{posting.fit_score:.0f}",
                "company": record["company"] if record else posting.company,
                "title": record["title"] if record else posting.title,
                "loc": record["location"] if record else posting.location,
                "src": (record["source"] if record else posting.source).split(":")[0],
            })
    report.table(rows, [("id", "ID", 5), ("score", "FIT", 4),
                        ("company", "COMPANY", 20), ("title", "TITLE", 0),
                        ("loc", "LOCATION", 16), ("src", "SOURCE", 10)])
    if any(posting.source == "himalayas" for posting in shown):
        print(f"  Himalayas {market.HIMALAYAS_URL}")
    print("  next: python jf.py apply <ID>\n")
    return 0


# ── eligible / digest / referrals / respond ──────────────────────────────────
def _bucket_rows(conn, bucket: str, limit: int):
    if bucket == "rejected":
        return [dict(row) for row in store.list_by_eligibility(conn, bucket, limit)]
    preferences, _ = search_settings(search_preferences_path())
    rows = store.list_by_eligibility(
        conn, bucket, limit,
        title_filter=lambda title: eligibility.matches_target_title(title, preferences),
    )
    return [dict(row) for row in rows]


def cmd_eligible(args) -> int:
    with store.session() as conn:
        rows = _bucket_rows(conn, args.bucket, args.limit)
    if not rows:
        print(f"\n  nothing in '{args.bucket}'.")
        if args.bucket == "eligible":
            print("  An opening at this level is rare — Visa India had 1 of 45 "
                  "— so an empty list\n  is the normal case, not a failure. "
                  "Check needs_eyeball too:\n    python jf.py eligible "
                  "--bucket needs_eyeball\n")
        else:
            print()
        return 0

    def why_of(row):
        return json.loads(row["eligibility_reasons"] or "[]")

    inferred = sum(1 for r in rows if eligibility.rests_on_inference(why_of(r)))
    print(f"\n  {len(rows)} in '{args.bucket}'")
    if inferred and args.bucket == "eligible":
        # Both kinds are legitimately eligible — Step 2 exists to answer
        # postings that state no number — but they are not equally strong, and a
        # list of 29 hides that 8 rest on a model's read unless it is said.
        print(f"  {len(rows) - inferred} rest on a requirement the posting "
              f"states; {inferred} on the model's read, marked *")
    print()
    report.table(
        [{"id": r["id"], "fit": f"{r['fit_score'] or 0:.0f}",
          "company": r["company"],
          "title": ("* " if eligibility.rests_on_inference(why_of(r)) else "")
                   + r["title"],
          "loc": r["location"] or "",
          "why": "; ".join(why_of(r))[:60]}
         for r in rows],
        [("id", "ID", 5), ("fit", "FIT", 4), ("company", "COMPANY", 18),
         ("title", "TITLE", 0), ("loc", "LOCATION", 18), ("why", "WHY", 60)])
    if any(row["source"] == "himalayas" for row in rows):
        print(f"  Himalayas {market.HIMALAYAS_URL}")
    print("  next: python jf.py apply <ID>     "
          "python jf.py referrals <ID>\n")
    return 0


def cmd_digest(args) -> int:
    with store.session() as conn:
        eligible = _bucket_rows(conn, "eligible", 200)
        eyeball = _bucket_rows(conn, "needs_eyeball", 300)
    text = notify.format_digest(eligible, eyeball,
                               when=date.today().isoformat())
    print()
    print(text)
    print()
    if not args.send:
        print("  (not sent — add --send)\n")
        return 0
    if not notify.configured(config):
        print("  TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set in .env.\n"
              "  Create a bot by messaging @BotFather, then read the chat id\n"
              "  from https://api.telegram.org/bot<token>/getUpdates\n")
        return 1
    ok = notify.send(text, config)
    print("  sent\n" if ok else "  send failed — digest printed above\n")
    return 0 if ok else 1


# ── daily ────────────────────────────────────────────────────────────────────
# The whole morning in one command, safe to run with nobody watching: sweep,
# gate, persist, push. This is the piece that makes the rest of the tool useful,
# because an eligible requisition is a rare event and postings close fast — the
# brief has to land on a phone at a fixed time whether or not anyone opened the
# tool. The engine runs on a Windows laptop, so a shut lid is the normal failure
# mode, which is why tools/install-schedule.ps1 sets -StartWhenAvailable.

DAILY_LOG = "daily.log"
DAILY_STATE = "daily_state.json"

# Before any brief has been delivered, everything currently eligible is news.
EPOCH = "1970-01-01T00:00:00+00:00"



def _daily_dir() -> Path:
    """Where the daily run keeps its log and its cursor.

    Derived from DB_PATH rather than DATA_DIR because both files are only
    meaningful relative to the database they describe: point the tool at a
    different database and it must not inherit that one's watermark.
    """
    return Path(config.DB_PATH).resolve().parent


def _daily_log(line: str) -> None:
    """Append one timestamped line to data/daily.log. Never raises.

    This is the only trace an unattended 08:00 run leaves behind, so a locked
    file or an unwritable directory must not be the thing that turns a good scan
    into a failed one.
    """
    try:
        path = _daily_dir() / DAILY_LOG
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{store.now()}  {line}\n")
    except OSError:
        pass


def _read_cursor() -> str:
    """The timestamp of the last *delivered* brief.

    A missing, empty or corrupt file reads as "never delivered". Erring that way
    costs one over-full digest; erring the other way costs a requisition.
    """
    try:
        raw = (_daily_dir() / DAILY_STATE).read_text(encoding="utf-8")
        stamp = str(json.loads(raw).get("last_delivered") or "").strip()
        return stamp if datetime.fromisoformat(stamp).tzinfo else EPOCH
    except (OSError, ValueError, AttributeError, TypeError):
        return EPOCH


def _write_cursor(stamp: str) -> bool:
    """Keep the legacy status file for operators. SQLite owns delivery receipts."""
    try:
        path = _daily_dir() / DAILY_STATE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"last_delivered": stamp}, indent=2) + "\n",
                        encoding="utf-8")
        return True
    except OSError as exc:
        print(f"  warning: could not record the last-run timestamp ({exc}).")
        return False


def _daily_pending(conn):
    """Freeze the legacy cutoff once. Match later deliveries by job and assessment."""
    conn.execute("""CREATE TABLE IF NOT EXISTS telegram_daily_start(
        slot INTEGER PRIMARY KEY CHECK(slot=1), floor TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS telegram_daily_items(
        job_id INTEGER PRIMARY KEY, bucket TEXT NOT NULL, assessed_at TEXT NOT NULL)""")
    start = conn.execute("SELECT floor FROM telegram_daily_start WHERE slot=1").fetchone()
    floor = start[0] if start else _read_cursor()
    preferences, _ = search_settings(search_preferences_path())
    groups = {"eligible": [], "needs_eyeball": []}
    rows = conn.execute(f"""
        SELECT j.id,j.title,j.company,j.location,j.url,j.source,j.fit_score,
               j.eligibility,j.eligibility_reasons,j.assessed_at
        FROM jobs j
        WHERE j.eligibility IN ('eligible','needs_eyeball') AND j.assessed_at > ?
          AND {store.active_job_sql('j')} AND {store.verified_eligibility_sql('j')}
          AND NOT EXISTS (SELECT 1 FROM telegram_daily_items sent
              WHERE sent.job_id=j.id AND sent.bucket=j.eligibility
                AND sent.assessed_at=j.assessed_at)
        ORDER BY j.assessed_at DESC,j.fit_score DESC,j.id""", (floor,))
    for row in rows:
        if eligibility.matches_target_title(row["title"], preferences):
            groups[row["eligibility"]].append(row)
    return floor, groups["eligible"], groups["needs_eyeball"]


def _daily_delivery(send, when, coverage):
    with store.session() as conn:
        floor, eligible, eyeball = _daily_pending(conn)
    text, shown = notify.digest_page(eligible, eyeball, when=when, coverage=coverage)
    print(f"\n{text}\n")
    if not send:
        status = "skipped"
        print("  (not sent — add --send)")
    elif not notify.configured(config):
        status = "unconfigured"
        print("  NOT SENT: Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env. "
              "Message @BotFather to create a bot.")
    elif not notify.send(text, config):
        status = "failed"
        print("  SEND FAILED — no receipt recorded. The next run will retry these jobs.")
    else:
        # Capture the exact assessment printed, even if the next sweep has
        # reclassified that job while Telegram was accepting this message.
        try:
            with store.session() as conn:
                conn.execute("INSERT OR IGNORE INTO telegram_daily_start VALUES (1,?)", (floor,))
                conn.executemany("""INSERT INTO telegram_daily_items VALUES (?,?,?)
                    ON CONFLICT(job_id) DO UPDATE SET
                    bucket=excluded.bucket,assessed_at=excluded.assessed_at""",
                    ((r["id"], r["eligibility"], r["assessed_at"]) for r in shown))
        except Exception:
            print("  Telegram accepted the brief but the local receipt failed. "
                  "Check your chat before retrying.")
            status = "receipt_failed"
        else:
            status = "ok"
            _write_cursor(store.now())
            pending = len(eligible) + len(eyeball) - len(shown)
            print(f"  sent · {len(shown)} shown · {pending} pending for a later brief")
    return status, len(eligible), len(eyeball)


def cmd_daily(args) -> int:
    """Send one bounded brief and signal partial or failed scans to the scheduler."""
    from contextlib import nullcontext
    from jobfinder import connections, workbench

    when = date.today().isoformat()
    print(f"\n> RoleTrail daily brief — {when}")
    try:
        profile = load_profile(args.resume, args.author)
        sweep = _sweep(profile, classify=not args.no_classify,
                       fetch_jds=not args.no_fetch_jds)
        scan, healthy, failures = workbench.source_coverage(sweep)
    except Exception as exc:
        print(f"\n  SCAN FAILED: {type(exc).__name__}: {exc}")
        print("  Delivery held. Check saved jobs with python jf.py eligible.")
        _daily_log(f"scan=failed:{type(exc).__name__} send=held exit=1")
        return 1

    if scan == "failed":
        if failures:
            print(f"  SCAN FAILED: {failures} source checks failed. Delivery held.")
        else:
            print("  No sources checked. Cannot determine whether the boards were quiet.")
            print("  0 new matches, 0 need a look · delivery held")
        code = int(bool(failures) or args.send)
        _daily_log(f"scan={scan} successful={healthy} failures={failures} send=held exit={code}")
        return code

    coverage = ""
    if scan == "partial":
        coverage = f"Partial coverage. {healthy} source checks succeeded and {failures} failed."
    try:
        # Keep the database writable while Telegram is pending, but prevent
        # simultaneous daily senders from selecting the same assessments.
        lock = connections._run_lock(config.DB_PATH, "telegram-daily") if args.send else nullcontext()
        with lock:
            send, eligible, eyeball = _daily_delivery(args.send, when, coverage)
    except Exception as exc:
        print(f"\n  BRIEF FAILED: {type(exc).__name__}. Check the daily log and any active run.")
        _daily_log(f"scan={scan} brief=failed:{type(exc).__name__} send=skipped exit=1")
        return 1

    code = int(scan != "ok" or send not in ("ok", "skipped"))
    fetched, new_count = len(sweep.postings), sweep.new_count
    print(f"\n  scan {scan} · {fetched} fetched, {new_count} new · "
          f"{eligible} new matches, {eyeball} need a look · send {send}\n")
    _daily_log(f"scan={scan} fetched={fetched} new={new_count} "
               f"successful={healthy} failures={failures} eligible={eligible} "
               f"eyeball={eyeball} send={send} exit={code}")
    return code


def cmd_referrals(args) -> int:
    with store.session() as conn:
        job = store.get_job(conn, args.job_id)
    if job is None:
        print(f"\n  no job with id {args.job_id}\n")
        return 1

    contacts = referrals.load_contacts(config.DATA_DIR / "referrals")
    if not contacts:
        print("\n  no contacts yet. Drop a CSV in data/referrals/ with columns:"
              "\n    name,company,team,function,source,req_id\n"
              "  Sources can include alumni, former colleagues and the requisition's team page.\n"
              "  These stay local and are never written to the database.\n")
        return 0

    ranked = referrals.rank(contacts, job, limit=args.limit)
    print(f"\n  {job['company']} — {job['title']}")
    if not ranked:
        print(f"\n  no contacts at {job['company']} in your CSVs.\n")
        return 0
    print(f"\n  {len(ranked)} contact(s), best first. A warm referral converts "
          f"at ~6.4%\n  against ~0.18% for cold apply, so this is the highest-"
          f"leverage list\n  in the tool. Write the messages yourself.\n")
    for contact, score, why in ranked:
        print(f"    {score:>5.0f}  {contact.name:<22} {why}")
    print()
    return 0


def cmd_respond(args) -> int:
    with store.session() as conn:
        try:
            store.set_response(conn, args.application_id, args.kind)
        except ValueError as exc:
            print(f"\n  {exc}\n")
            return 1
    meaning = {
        "knockout": "minutes — an ATS form answer knocked it out, not the resume",
        "human": "days — someone actually read it",
        "silence": "no reply — queue filtering",
    }[args.kind]
    print(f"\n  application {args.application_id}: {args.kind}\n  {meaning}\n")
    return 0


# ── apply ────────────────────────────────────────────────────────────────────
def _check_apply(conn, job_id):
    from jobfinder.advisor_review import require_current_job

    job = store.get_job(conn, job_id)
    if job is None:
        raise ValueError(f"No job with id {job_id}. Run `jf find` first.")
    require_current_job(job, job_id)
    if job["status"] == "applied" or conn.execute(
        "SELECT 1 FROM applications WHERE job_id=? AND (applied_at IS NOT NULL OR outcome!='prepared')",
        (job_id,)
    ).fetchone():
        raise ValueError("A submission is already recorded for this job. Open the tracker.")
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='application_email_receipts'").fetchone():
        if conn.execute("""SELECT 1 FROM application_email_receipts r
                        JOIN applications a ON r.app=a.id
                        WHERE a.job_id=? AND r.state IN ('reserved','uncertain')""", (job_id,)).fetchone():
            raise ValueError("Check the outstanding email receipt before preparing this job.")
    return job


def cmd_apply(args) -> int:
    profile = load_profile(args.resume, args.author)
    try:
        with store.session() as conn:
            job = _check_apply(conn, args.job_id)
    except ValueError as exc:
        print(f"  {exc}")
        return 1

    jd = "" if job["description_is_summary"] else job["description"] or ""
    try:
        description, location = saved_description(job)
        if description and (description != jd or location != (job["location"] or "")):
            with store.session() as conn:
                store.set_job_details(conn, args.job_id, description, location)
        jd = description
    except Exception as exc:  # noqa: BLE001
        print(f"  could not re-fetch: {exc}")
    if len(jd) < 200:
        print(f"\n  Not enough job description text to tailor against "
              f"({len(jd)} chars). Open {job['url']} , copy the "
              f"Responsibilities and Requirements into a file, then:\n"
              f"    python jf.py tailor --jd <file> --company "
              f"{job['company']!r} --role {job['title']!r}\n")
        return 1

    company = args.company or job["company"]
    role = args.role or job["title"]
    print(f"\n> Tailoring for {role} at {company}  (job {args.job_id})")

    try:
        result = _run_tailor(profile, jd, company, role, args)
    except tailor.TailorAborted as exc:
        print(f"\n  ABORTED: {exc}\n")
        return 2
    except compiler.CompileError as exc:
        print(f"\n  COMPILE FAILED: {exc}\n")
        return 3

    try:
        _persist(result, job_id=args.job_id,
                 outcome="applied" if args.mark_applied else "prepared",
                 channel=args.channel)
    except ValueError as exc:
        print(f"  No record written. {exc}")
        return 1
    _card(profile, result)
    if job["url"]:
        print(f"  Apply at: {job['url']}\n")
    return 0


# ── batch ────────────────────────────────────────────────────────────────────
def cmd_batch(args) -> int:
    profile = load_profile(args.resume, args.author)
    targets: list[dict] = []

    if args.jobs:
        targets = json.loads(Path(args.jobs).read_text(encoding="utf-8"))
    elif args.top:
        with store.session() as conn:
            for row in store.list_jobs(conn, limit=args.top,
                                       min_score=args.min_score):
                targets.append({"company": row["company"], "role": row["title"],
                                "job_id": row["id"],
                                "description": row["description"]})
    else:
        print("\n  Provide --jobs jobs.json or --top N\n")
        return 1

    print(f"\n> Batch: {len(targets)} target(s)\n")
    rows = []
    for index, target in enumerate(targets, 1):
        company = target.get("company", "?")
        role = target.get("role", "?")
        print(f"  --- [{index}/{len(targets)}] {company} / {role}")
        try:
            jd = target.get("description") or manual.read_jd(
                target.get("jd"), target.get("jd_text"), target.get("jd_url"))
            result = _run_tailor(profile, jd, company, role, args)
            _persist(result, job_id=target.get("job_id"))
            rows.append({"company": company, "role": role,
                         "kw": len(result.keywords),
                         "cov": f"{result.coverage}%" if result.coverage
                                is not None else "-",
                         "pages": result.page_count or "-",
                         "out": Path(result.pdf_path or result.tex_path).name})
        except Exception as exc:  # noqa: BLE001 - one failure must not stop all
            print(f"      FAILED: {type(exc).__name__}: {exc}")
            rows.append({"company": company, "role": role, "kw": "-",
                         "cov": "-", "pages": "-",
                         "out": f"FAILED: {type(exc).__name__}"})

    print()
    report.hr("=")
    print("  BATCH SUMMARY")
    report.hr("=")
    report.table(rows, [("company", "COMPANY", 18), ("role", "ROLE", 22),
                        ("kw", "KW", 4), ("cov", "COV", 6),
                        ("pages", "PG", 3), ("out", "OUTPUT", 0)])
    return 0


# ── pipeline ─────────────────────────────────────────────────────────────────
def cmd_pipeline(args) -> int:
    with store.session() as conn:
        if args.set_outcome:
            application_id, outcome = args.set_outcome
            store.set_outcome(conn, int(application_id), outcome)
            print(f"\n  application {application_id} -> {outcome}\n")
            return 0

        if args.by_channel:
            print("\n  Conversion by channel")
            report.hr()
            funnel = store.channel_funnel(conn)
            if not funnel:
                print("  (nothing sent yet — `jf apply <id> --mark-applied "
                      "--channel referral`)\n")
                return 0
            print(report.channel_table(funnel))
            print("\n  Response latency — what actually rejected you")
            report.hr()
            print(report.latency_table(store.response_latency_buckets(conn)))
            print("\n  Benchmark, measured across 38M applications: warm "
                  "referral ~6.4% application-to-offer,\n  being sourced ~1.5%, "
                  "cold apply and LinkedIn Easy Apply ~0.18%. If your own\n  "
                  "numbers say a channel is dead, stop feeding it.\n")
            return 0

        if args.keywords:
            print("\n  What the target market actually asks for")
            report.hr()
            frequency = store.keyword_frequency(conn, limit=args.limit)
            if not frequency:
                print("  (no keywords stored yet — run `jf tailor` first)\n")
                return 0
            have = " ".join(load_profile(args.resume, args.author).skills).lower()
            report.table(
                [{"kw": keyword, "n": count,
                  "have": "yes" if keyword in have else "-"}
                 for keyword, count in frequency],
                [("n", "JDS", 4), ("kw", "KEYWORD", 0), ("have", "ON CV", 6)])
            return 0

        applications = store.list_applications(conn, limit=args.limit)
        if not applications:
            print("\n  no applications recorded yet\n")
            return 0
        print("\n  Applications")
        report.hr()
        report.table(
            [{"id": a["id"], "company": a["company"], "role": a["role"],
              "cov": f"{a['ats_coverage']}%" if a["ats_coverage"] is not None
                     else "-",
              "pg": a["page_count"] or "-", "outcome": a["outcome"],
              "when": (a["created_at"] or "")[:10]}
             for a in applications],
            [("id", "ID", 4), ("when", "DATE", 10), ("company", "COMPANY", 18),
             ("role", "ROLE", 0), ("cov", "COV", 6), ("pg", "PG", 3),
             ("outcome", "OUTCOME", 10)])

        breakdown = store.coverage_by_outcome(conn)
        if len(breakdown) > 1:
            print("  Mean keyword coverage by outcome")
            report.table([dict(row) for row in breakdown],
                         [("outcome", "OUTCOME", 12), ("n", "N", 4),
                          ("avg_cov", "AVG COVERAGE", 0)])
        print(f"  set an outcome: python jf.py pipeline --set-outcome <id> "
              f"<{'|'.join(store.OUTCOMES)}>\n")
    return 0


# ── serve ────────────────────────────────────────────────────────────────────
def cmd_serve(args) -> int:
    """Local web UI over the same core the CLI uses."""
    from ipaddress import ip_address

    host = "127.0.0.1" if args.host.lower() == "localhost" else args.host
    try:
        address = ip_address(host)
    except ValueError:
        address = None
    if address is None or not address.is_loopback:
        print("\n  RoleTrail listens on loopback only. See docs/remote-access.md.\n",
              file=sys.stderr)
        return 2

    try:
        import uvicorn
    except ImportError:
        print("\n  uvicorn is not installed. Run:")
        print("    .venv/Scripts/python.exe -m pip install -r requirements.txt\n")
        return 1

    from jobfinder.web import app

    authority = f"[{address}]" if address.version == 6 else str(address)
    print()
    report.hr("=")
    print(f"  ROLETRAIL — http://{authority}:{args.port}")
    report.hr("=")
    print("  Every route calls the same functions as the CLI; the UI is a skin.")
    print("  Ctrl-C to stop.")
    report.hr("=")
    print()
    uvicorn.run(app, host=str(address), port=args.port, log_level="warning", access_log=False,
                proxy_headers=True, forwarded_allow_ips="127.0.0.1,::1")
    return 0


# ── ICA ──────────────────────────────────────────────────────────────────────
def cmd_ica_models(args) -> int:
    """List what the ICA gateway offers, and check the configured model."""
    _, spec = llm.resolve_provider("ica")
    namespace = args.namespace or config.ICA_NAMESPACE
    print()
    report.hr("=")
    print(f"  ICA MODELS — namespace '{namespace}'")
    report.hr("=")
    print(f"  {llm.ica_list_url(spec['base_url'], namespace)}")
    print("  (listing endpoints on this gateway can take up to a minute)")
    report.hr()

    try:
        items = llm.list_ica_models(namespace)
    except llm.LLMError as exc:
        print(f"\n  {exc}\n")
        return 1

    ids = [str(item.get("id") or item.get("name") or "") for item in items]
    shown = ([i for i in ids if args.grep.lower() in i.lower()]
             if args.grep else ids)
    for model_id in sorted(shown):
        marker = " <- configured" if model_id == spec["model"] else ""
        print(f"    {model_id}{marker}")
    print(f"\n  {len(ids)} available"
          + (f", {len(shown)} matching {args.grep!r}" if args.grep else ""))

    report.hr("=")
    if spec["model"] in ids:
        print(f"  ICA_MODEL={spec['model']} is valid on this gateway")
        code = 0
    else:
        print(f"  ICA_MODEL={spec['model']} is NOT in the list above.")
        close = [i for i in ids if spec["model"].split("-")[0] in i]
        if close:
            print(f"  Closest available: {', '.join(sorted(close))}")
        code = 1
    report.hr("=")
    print()
    return code


def cmd_ica_probe(args) -> int:
    """Discover the ICA gateway's wire format and print the .env lines."""
    _, spec = llm.resolve_provider("ica")
    print()
    report.hr("=")
    print("  ICA GATEWAY PROBE")
    report.hr("=")
    print(f"  base   {spec['base_url']}")
    print(f"  model  {spec['model']}")
    print("  This sends a few tiny 'Say OK' requests to find the invoke path,")
    print("  auth header and body shape. No resume data is sent.")
    report.hr()

    try:
        found = llm.probe_ica(verbose=True)
    except llm.LLMError as exc:
        print(f"\n  {exc}\n")
        return 1

    report.hr("=")
    if not found:
        print("  Could not determine the wire format.")
        print("  If every attempt reported an invalid or expired credential,")
        print("  regenerate the key: ICA UI -> Settings -> API Keys -> ICA APIs.")
        report.hr("=")
        print()
        return 1

    print("  Working combination found. Add these to .env:\n")
    for key, value in found.items():
        print(f"    {key}={value}")
    report.hr("=")
    print()
    return 0


# ── boards ───────────────────────────────────────────────────────────────────
def cmd_boards(args) -> int:
    from jobfinder.discover import ats_boards

    specs = [("greenhouse", t) for t in config.GREENHOUSE_BOARDS]
    specs += [("lever", t) for t in config.LEVER_BOARDS]
    specs += [("ashby", t) for t in config.ASHBY_BOARDS]
    if args.token:
        specs = [(args.kind, args.token)]

    if not specs:
        print("\n  No boards configured. Add tokens to GREENHOUSE_BOARDS, "
              "LEVER_BOARDS or ASHBY_BOARDS in jobfinder/config.py, or probe "
              "one directly:\n    python jf.py boards --kind greenhouse "
              "--token stripe\n")
        return 1

    print()
    rows = []
    for kind, token in specs:
        ok, message = ats_boards.probe(kind, token)
        rows.append({"kind": kind, "token": token,
                     "status": "ok" if ok else "FAIL", "detail": message})
    report.table(rows, [("status", "STATUS", 6), ("kind", "BOARD", 11),
                        ("token", "TOKEN", 20), ("detail", "DETAIL", 0)])
    return 0


# ── argument parsing ─────────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jf", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_common(sub):
        sub.add_argument("--resume", help="path to the master .tex "
                         f"(default: {config.DEFAULT_MASTER_TEX})")
        sub.add_argument("--author", help=f"default: {config.DEFAULT_AUTHOR}")

    def add_tailoring(sub):
        add_common(sub)
        sub.add_argument("--output", default=config.DEFAULT_OUTPUT)
        sub.add_argument("--provider", choices=sorted(config.PROVIDERS),
                         help=f"default: {config.DEFAULT_PROVIDER}")
        sub.add_argument("--skip-compile", action="store_true",
                         help="write the .tex only; compile on Overleaf")
        sub.add_argument("--allow-new-claims", action="store_true",
                         help="proceed despite the fabrication guard. Only if "
                              "you can defend every flagged claim.")
        sub.add_argument("--install-engine", action="store_true",
                         help="download tectonic if no engine is present")

    doctor = subparsers.add_parser("doctor", help="check the environment")
    add_common(doctor)
    doctor.add_argument("--install-engine", action="store_true")
    doctor.add_argument("--ping", action="store_true",
                        help="spend one tiny live call to prove the API key "
                             "actually works (catches expired keys)")
    doctor.set_defaults(func=cmd_doctor)

    tailor_cmd = subparsers.add_parser("tailor", help="tailor against one JD")
    add_tailoring(tailor_cmd)
    tailor_cmd.add_argument("--jd", help="path to a job description file")
    tailor_cmd.add_argument("--jd-text", help="job description inline")
    tailor_cmd.add_argument("--jd-url", help="URL to scrape the JD from")
    tailor_cmd.add_argument("--company", required=True)
    tailor_cmd.add_argument("--role", required=True)
    tailor_cmd.set_defaults(func=cmd_tailor)

    find = subparsers.add_parser("find", help="search sources and store results")
    add_common(find)
    find.add_argument("--limit", type=int, default=30)
    find.add_argument("--min-score", type=float, default=50.0)
    find.add_argument("--no-classify", action="store_true",
                      help="skip the LLM band classifier; rows with no stated "
                           "years go to needs_eyeball instead")
    find.add_argument("--no-fetch-jds", action="store_true",
                      help="do not fetch descriptions for gate candidates "
                           "(faster, but almost nothing can reach 'eligible')")
    find.set_defaults(func=cmd_find)

    regate = subparsers.add_parser(
        "regate", help="re-score and re-gate stored jobs after a rule change")
    add_common(regate)
    regate.add_argument("--classify", action="store_true",
                        help="also ask the LLM classifier about rows with no "
                             "stated years (spends tokens)")
    regate.add_argument("--fetch-jds", action="store_true",
                        help="fetch missing job descriptions for candidates "
                             "(network; off by default)")
    regate.add_argument("--limit", type=int, default=15,
                        help="how many moved rows to list per direction")
    regate.set_defaults(func=cmd_regate)

    daily = subparsers.add_parser(
        "daily", help="scan, gate, persist and push the brief — unattended")
    add_common(daily)
    daily.add_argument("--send", action="store_true",
                       help="push one brief to Telegram. Unshown jobs remain pending. "
                            "Without this flag, only print the preview.")
    daily.add_argument("--no-classify", action="store_true",
                       help="skip the LLM band classifier")
    daily.add_argument("--no-fetch-jds", action="store_true",
                       help="do not fetch descriptions for gate candidates")
    daily.set_defaults(func=cmd_daily)

    eligible = subparsers.add_parser(
        "eligible", help="requisitions you actually qualify for")
    eligible.add_argument("--bucket", default="eligible",
                          choices=list(eligibility.BUCKETS))
    eligible.add_argument("--limit", type=int, default=50)
    eligible.set_defaults(func=cmd_eligible)

    digest = subparsers.add_parser("digest", help="the daily brief")
    digest.add_argument("--send", action="store_true",
                        help="also push it to Telegram")
    digest.set_defaults(func=cmd_digest)

    refs = subparsers.add_parser(
        "referrals", help="named humans tied to a requisition")
    refs.add_argument("job_id", type=int)
    refs.add_argument("--limit", type=int, default=25)
    refs.set_defaults(func=cmd_referrals)

    respond = subparsers.add_parser(
        "respond", help="record how an application came back")
    respond.add_argument("application_id", type=int)
    respond.add_argument("kind", choices=list(store.RESPONSE_KINDS))
    respond.set_defaults(func=cmd_respond)

    apply_cmd = subparsers.add_parser("apply", help="tailor a stored job")
    add_tailoring(apply_cmd)
    apply_cmd.add_argument("job_id", type=int)
    apply_cmd.add_argument("--company", help="override the stored company")
    apply_cmd.add_argument("--role", help="override the stored title")
    apply_cmd.add_argument("--mark-applied", action="store_true",
                           help="record it as applied, not just prepared")
    # Channel is the single most informative field in the tracker: measured
    # application-to-offer is ~6.4% for a warm referral against ~0.18% for cold
    # apply. Without it, `pipeline --by-channel` cannot tell you which of your
    # own channels is working.
    apply_cmd.add_argument("--channel", default="cold_apply",
                           choices=["referral", "recruiter_inbound",
                                    "hiring_manager_email", "careers_page",
                                    "cold_apply", "job_board", "internal",
                                    "contest"],
                           help="how this application reached the employer")
    apply_cmd.set_defaults(func=cmd_apply)

    batch = subparsers.add_parser("batch", help="tailor for many targets")
    add_tailoring(batch)
    batch.add_argument("--jobs", help="jobs.json with company/role/jd entries")
    batch.add_argument("--top", type=int, help="take the top N stored jobs")
    batch.add_argument("--min-score", type=float, default=60.0)
    batch.set_defaults(func=cmd_batch)

    pipeline = subparsers.add_parser("pipeline", help="applications and signal")
    add_common(pipeline)
    pipeline.add_argument("--limit", type=int, default=40)
    pipeline.add_argument("--keywords", action="store_true",
                          help="most-requested keywords across every JD seen")
    pipeline.add_argument("--set-outcome", nargs=2,
                          metavar=("APPLICATION_ID", "OUTCOME"))
    pipeline.add_argument("--by-channel", action="store_true",
                          help="conversion per channel, plus response latency "
                               "as a rejection-mechanism diagnostic")
    pipeline.set_defaults(func=cmd_pipeline)

    serve = subparsers.add_parser("serve", help="run the local web UI")
    serve.add_argument("--host", default="127.0.0.1",
                       help="loopback address (default: 127.0.0.1)")
    serve.add_argument("--port", type=int, default=8765)
    serve.set_defaults(func=cmd_serve)

    ica = subparsers.add_parser("ica-probe",
                                help="discover the ICA gateway wire format")
    ica.set_defaults(func=cmd_ica_probe)

    ica_models = subparsers.add_parser(
        "ica-models",
        help="list models on the ICA gateway and validate ICA_MODEL")
    ica_models.add_argument("--namespace", choices=config.ICA_NAMESPACES,
                            help=f"default: {config.ICA_NAMESPACE}")
    ica_models.add_argument("--grep", help="filter the listing")
    ica_models.set_defaults(func=cmd_ica_models)

    boards = subparsers.add_parser("boards", help="probe ATS board tokens")
    boards.add_argument("--check", action="store_true", default=True)
    boards.add_argument("--kind", choices=("greenhouse", "lever", "ashby"),
                        default="greenhouse")
    boards.add_argument("--token")
    boards.set_defaults(func=cmd_boards)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("\n  interrupted\n")
        return 130
    except (llm.LLMError, FileNotFoundError, ValueError) as exc:
        print(f"\n  ERROR: {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
