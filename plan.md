# RoleTrail execution plan

**Goal:** one applicant finds an eligible job, gets one correct alert, applies, and sees the exact submission after a restart.

- Branch: `balaji` · Baseline commit: `595ed86` · Started: 13 Dec 2026
- This file tracks **what is done and what is next**. It adds no new scope.
- Details stay in [pilot-plan](docs/pilot-plan.md) (steps 1–4) and [ENGINEERING.md](ENGINEERING.md) §9.2 (T0–T7).

## 1. Where we are

| | |
| --- | --- |
| **Now** | 60 workflows, about 26,000 lines of Python, 34 docs, 2,000+ passing tests |
| **Problem** | Many features, none proven end to end. No single list says what is finished |
| **Adding** | One ordered list. One gate per phase. Nothing new until the gate passes |
| **After** | A working pilot used daily, then growth based on real results |

**Measured on this Mac, 13 Dec 2026, before any fix (all ran, not read). Current results are in section 9:**

| Check | Result |
| --- | --- |
| Python tests, Chrome set | 2,000 pass · 1 fail · 12 skipped |
| The 1 failure | `test_launch_roletrail.py:151` uses a socket option macOS does not have. Test only |
| Browser-assistant tests | 17 of 17 pass |
| Lint | clean |
| Offline import, run twice | 1,298 companies + 29 openings, then 0 + 0 |
| Live feeds | 5 of 5 answer, 284 listings |
| Title matches in those 284 | 5. Two of the five are outside the target locations |
| Wrong alerts (simulated) | US-only, Berlin on-site and bare "Remote" roles **all reach the phone** |
| Test isolation | `test_eligibility.py:800` opens the real `data/jobfinder.db` |

## 2. Scope

| In (pilot) | Frozen until Phase 5 passes |
| --- | --- |
| Local app + SQLite, one applicant | Vercel hosting, Docker |
| 5 employer boards, then more | Gmail, X, Instagram, social intake |
| Telegram alerts | WhatsApp, Notion, owner email |
| Manual application + tracker | Automatic email applications (Level 4) |
| Local résumé studio | Agent team, cold outreach, LaTeX + AI tailoring |

**Frozen means:** the code stays and its tests must pass. No new work, no refactor of `web.py` (1,904 lines) or `jf.py` (1,569 lines).

## 3. Target flow

```mermaid
flowchart TD
    A[5 employer boards] -->|poll 1-3 min| B[Monitor]
    B -->|title match| C{Eligibility rules}
    C -->|passes| D[Telegram alert]
    C -->|rejected or location unclear| E[All jobs only]
    D -->|saved too| E
    E -->|owner reviews| F[Resume studio]
    F -->|approved PDF| G[Owner applies on employer site]
    G -->|record it| H[Tracker and follow-up]
```

## 4. Phases

Finish a phase, pass its gate, then start the next.

| # | Phase | Maps to | Gate (pass or fail) | Who | Status |
| --- | --- | --- | --- | --- | --- |
| 0 | Baseline | T0 | App opens, tests run, import counts match, 0 sends | Claude | **Done** |
| 1 | Correct alerts | Pilot 1 · T2 | US-only job: 0 alerts, still in All jobs (needs `prepare: true`). India job: exactly 1 alert over repeated scans | Claude | **Done** |
| 2 | Prove the feeds | Pilot 2 · T1 | 2 complete checks on each of 5 boards. A failed check keeps the old snapshot. One new live role links to the employer | Claude | **Done**. All tasks closed |
| 3 | Prove recovery and Telegram | Pilot 4 · T3 | Restart, 429 and lost reply give 0 duplicates. One real test message arrives | Claude, then **owner** | Code done. Waits for 3.3, 3.4 and your check-in address (3.7) |
| 4 | One real application | Pilot 3 · T4, T5 | After restart: 1 submission with exact résumé, date, channel, follow-up | **Owner** + Claude | Rehearsed, drafts ready. Waits for the owner to apply |
| 5 | Run it for 2 weeks | T7 | Daily use. Report: alerts, wrong alerts, missed jobs, applications, replies | **Owner** + Claude | To do |
| 6 | Grow, one item at a time | T6 | Each addition has its own test, account and off switch | Decide after 5 | Frozen |

### Phase 1 tasks

| ID | Task | Files | Status |
| --- | --- | --- | --- |
| 1.1 | Failing tests first | `tests/test_alert_policy.py` | **Done** |
| 1.2 | One shared alert rule that reuses `eligibility.assess` | `jobfinder/alert_policy.py` | **Done** |
| 1.3 | Use it when queueing, on restart and just before sending | `watch.py`, `monitor.py`, `monitor_state.py` | **Done** |
| 1.4 | Keep suppressed jobs in All jobs and show why on `/monitor` | `priority_prepare.py`, `monitor_ui.py` | **Done** |
| 1.5 | Stop the test suite creating the real database. One test still reads it if it exists | `tests/test_eligibility.py` | **Done** |

### Phase 2 tasks

| ID | Task | Status |
| --- | --- | --- |
| 2.1 | Two complete live checks on 5 boards, preview only | **Done** |
| 2.2 | Failed check keeps the previous snapshot | **Done** |
| 2.2b | A newly posted live role is saved and its link opens the employer posting | **Done** with a real Paytm role made to look new in an isolated copy |
| 2.3 | Choose more boards. All 93 checked, shortlist below | **Done**: Stripe, Databricks, Smartsheet, Rubrik added at 15 min, preview |
| 2.4 | Full scan of jobs already open | **Done**: 14,323 jobs, 7 eligible, 142 to check, 0 sent |
| 2.5 | Job list is slow with real data: 5–8 s | **Done**: about 1.3 s on reload |

**Task 2.5 fix:**

- **Cause:** `catalog.py:123` kept 12,000 results, but there are 14,509 jobs. Every page load recalculated all of them.
- **Second cause:** `eligibility.py:571` split the same target titles into words again for every job. This also slowed `/api/brief`.
- **Change:** the limit is 50,000 and title words are remembered. `tests/test_catalog_scale.py` uses 14,500 jobs.
- **Measured on the running app:** job list 5.2 s to 1.3 s, All jobs 7.6 s to 1.4 s, brief 2.9 s to 1.3 s.
- **Not fixed by this:** the first load after a restart, 3.7 s for matches and 7.6 s for All jobs.
- **Rollback:** `git revert <sha>`. No stored data changes.

**Board shortlist (13 Dec 2026, roles that pass title, location and eligibility rules):**

| Board | Roles now | Board | Roles now |
| --- | --- | --- | --- |
| `greenhouse:stripe` | 5 | `greenhouse:gitlab` | 1 |
| `greenhouse:databricks` | 3 | `greenhouse:twilio` | 1 |
| `greenhouse:smartsheet` | 3 | `greenhouse:coinbase` | 1 |
| `greenhouse:rubrik` | 2 | `greenhouse:turing` | 1 |
| `ashby:snowflake` | 1 | HackerRank, G2, Paytm (already on) | 1 each |

- 11,770 jobs on 92 boards, 785 title matches, **21** pass. `greenhouse:amplitude` did not answer.
- Groww and Observe.AI are on now and have 0 matching roles.
- This counts open jobs today, not new jobs per day.

### Phase 3 tasks

| ID | Task | Status |
| --- | --- | --- |
| 3.1 | Simulate restart, 429 and lost Telegram reply | **Done** `tests/test_monitor_recovery.py` |
| 3.2 | Back up and restore both databases into a separate folder | **Done** `jobfinder/backup.py` |
| 3.3 | Create a private bot, add token and chat ID to `.env` | **Owner** |
| 3.4 | Send one approved test alert | **Owner** approves |
| 3.5 | Run the monitor at login on a Mac | Installer **done** and tested. Owner chose not to install it yet (13 Dec) |
| 3.6 | Tests must not read the owner's private settings | **Done** `tests/conftest.py` |
| 3.7 | An outside service warns when the monitor stops | Code **done** `jobfinder/outage.py`, off by default. **Owner** adds `JF_OUTAGE_URL` and confirms one warning |

### Phase 4 tasks

| ID | Task | Status |
| --- | --- | --- |
| 4.0 | Rehearse with a made-up résumé in an isolated copy. Nothing sent to an employer | **Done** |
| 4.1 | Add résumé text to `private/priority-master.txt` | **Done**, combined from the owner's own résumé versions. Owner to read it once |
| 4.2 | Set titles, locations and work start date in Search preferences | **Done**: start date and skills from the résumé, default titles and cities. Owner confirmed the start date |
| 4.2b | Prepare drafts for the best matches | **Done**: Parspec is the first choice, still open on 13 Dec. None approved, none sent |
| 4.3 | Review draft, apply by hand, record it, restart, check the record | **Owner** + Claude |

### Review fixes (14 Dec 2026)

An independent review of `1da7b94` reported 10 failing checks. All 10 were reproduced with our own tests and now pass (`tests/test_review_findings.py`). The reviewer's own file, `test_roletrail_pilot.py`, was not supplied and still has to be run.

| ID | Problem | Root cause | Fix |
| --- | --- | --- | --- |
| A | "8+ years" in a title, or a contract type field, still alerts | `alert_policy.py:13` repeats only part of the **For you** rules in `catalog.py` | One shared rule used by both |
| B | An edited job, changed profile or old queue is sent without a full check | `monitor_state.py` rechecks title and location only, and a retry puts the job back unchecked | Save each full decision with the profile and snapshot it used. Send only if both are current |
| C | A bad date field drops the description and alerts | `ats_boards.py:143` crashes on a number, `alert_policy.py` then guesses | Read the date safely. Hold anything unreadable |
| D | New cities or titles leave old decisions in place | `priority_prepare.py` ignores profile changes, `watch.py` keeps `non_target` | Recheck jobs from the last 24 hours. Alert at most once |
| E | An interrupted restore can leave Telegram on, or mix with existing data | `backup.py` copies straight into the target | Prepare in a staging folder, write preview first, undo on failure, refuse any private data |
| F | A clock set back stops all checks, but the health signal still says OK | `outage.py` accepts future times, the next check stays in the future | Accept only past times. Repair impossible schedules |
| G | A bad warning address breaks the settings screen | `monitor.py` reads it in the shared settings code | Check it only when the monitor starts |

**Proposed while fixing. Owner to confirm:**

- **Wider cities or titles:** a job first seen in the last 24 hours can alert once. Older jobs need **Recheck** in Search preferences.
- **Health signal:** a board counts as current for 10 minutes or two intervals, whichever is longer. It was 30 minutes.
- **No or shortened description:** the job can still alert, because For you also shows it. Unreadable data never alerts. Today 0 of 117 title matches on 8 boards are affected.

**Second round, 14 Dec 2026** (`tests/test_listing_status.py`):

- **Closed jobs:** two complete checks of the employer's board must miss a job. Then it leaves For you, digests and drafts, shows as "No longer listed" in All jobs, and its draft cannot be approved. The draft and approved files stay. It returns by itself if the job is listed again. Works only for boards the monitor checks.
- **Status screen:** shows the last outside signal next to the heartbeat.
- **Requisition number:** saved for display only. Stripe publishes the text "See Opening ID" for 728 jobs, which is dropped. It never identifies or merges jobs.

**Not changed, with the reason:**

- **Catalog above 50,000 jobs:** would be slow again. Today it holds 14,509.
- **`delivery: auto`** sends through Telegram once a bot is configured. This is older, documented behaviour. The local settings say `preview`.
- **Health signal in preview:** a continuous preview still sends it when an address is set. This is intended.
- **Broken links in a database:** backup and restore warn, and do not refuse. Refusing could block a real recovery.
- **Provider cooldowns:** a clock set back does not shorten them.
- **Killed restore:** can leave a `.roletrail-restore-` folder behind. Preview is already on by then.

**Rollback:** `git revert <sha>`. One new table, `monitor_decisions`, is ignored by older code.

## 5. Phase 1 fix: root cause and rollback

- **Symptom:** a job marked "Remote, US residents only" sends a phone alert.
- **Root cause:** `watch.py:268` decides "alert or not" from the **title only**. Location and experience rules run later, when the job is saved.
- **Same gap in two more places:** the restart check and the send step in `monitor_state.py`. Both now need a full, current decision. See Review fixes.
- **Also affected:** the older `python -m jobfinder.watch --send`, because it calls the same `_scan`.
- **New rule:**

| Eligibility result | Alert? |
| --- | --- |
| Definite rejection (location, experience, contract, avoided title) | No |
| Location unclear (bare "Remote", worldwide, "2 Locations") | No. Saved for review |
| Only experience unclear | Yes. Most job posts do not state years |
| Broad `bengaluru_tech` scope | Unchanged. It is a labelled city-wide filter |

- **Storage:** one new state value, `screened`, in the existing `state` column. No migration.
- **Side effect:** `python -m jobfinder.watch` now always downloads full Greenhouse descriptions, so each check is larger.
- **Rollback:** `git revert <sha>`. Old code does not select `screened` rows for sending (read only, not run).

## 6. Decisions for the owner

| Question | Default in use now |
| --- | --- |
| Alert on unclear remote jobs? | No, review them in the app (ENGINEERING §9.4) |
| Alert for Hyderabad, Pune, Noida and other Indian cities? | No. The default search is Bengaluru + remote India. Add cities in Search preferences |
| Which employers after the first five? | Keep the five |
| Minimum salary? | Not set |
| Which machine stays awake for the monitor? | Decided 13 Dec: none for now. Phase 5 starts when the owner picks one. On a Mac, keep the checkout outside `~/Documents` |
| Update `main`? | Decided 13 Dec: no. All work stays on `balaji` |

## 7. Working rules

1. One phase at a time. A new idea goes to Phase 6, not into the current work.
2. Bug order: failing test, root cause, fix, full suite.
3. `delivery` stays `preview` until task 3.4 is approved.
4. Private data stays in `private/`, `master/`, `.env` and `data/`. All are ignored by Git.
5. A task is done only when its command was run and the result is in section 9.

## 8. Commands

```sh
export CHROMIUM="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
.venv/bin/python -m ruff check
.venv/bin/python -m pytest tests/ -q -rs
node --test tools/apply-assist/tests/*.mjs
.venv/bin/python -m jobfinder.monitor run --once --preview
.venv/bin/python jf.py serve      # http://127.0.0.1:8765
.venv/bin/python -m jobfinder.backup create      # stop the monitor and dashboard first
tools/install-monitor.sh install | status | uninstall
```

## 9. Evidence log

| Date | Task | Result |
| --- | --- | --- |
| 13 Dec 2026 | Phase 0 | Numbers in section 1. No message sent |
| 13 Dec 2026 | 1.1 | Before the fix: 12 of 18 new tests failed |
| 13 Dec 2026 | 1.2–1.5 | After: 23 of 23 pass (5 added in review). Full suite 2,023 pass, 1 fail (macOS only, see section 1), 12 skipped |
| 13 Dec 2026 | 1.3 | Live listings: 5 title matches, 3 in Bengaluru allowed, 2 in the US blocked |
| 13 Dec 2026 | 2.1 | 4 complete checks on each of 5 boards, 284 listings each time, 0 sent |
| 13 Dec 2026 | 2.2 | Network cut: 5 checks failed, 284 listings kept, 0 marked missing. Next run recovered |
| 13 Dec 2026 | CI | `1a641e0` passed on Linux and Windows |
| 13 Dec 2026 | 2.2b | Real process, isolated copy: 1 alert queued, 1 job saved, link opens, 0 duplicates on the second run |
| 13 Dec 2026 | 3.1 | Real worker killed and restarted around a send. 5 tests pass. Breaking the code on purpose makes them fail |
| 13 Dec 2026 | 3.2 | Restored into a fresh clone with equal rows. Damaged copy and overwrite both refused |
| 13 Dec 2026 | 3.5 | Real launchd: healthy in 2 s, restarted 58 s after a kill, removed cleanly |
| 13 Dec 2026 | 3.5 | Found: a service using files in `~/Documents` hangs until macOS access is allowed. Installer now detects this |
| 13 Dec 2026 | 3.6 | With owner settings present: 52 failures before, 0 after |
| 13 Dec 2026 | All | Full suite 2,053 pass, 0 fail, 7 skipped. Browser assistant 17 of 17 |
| 13 Dec 2026 | 4.0 | Preferences, draft, approval, one-page PDF, submission record, restart. 1 submission kept with the same PDF, date, channel and follow-up. Second submission refused. Backup restored it |
| 13 Dec 2026 | CI | `2b03e11` passed on Linux and Windows |
| 13 Dec 2026 | 2.3, 2.4 | 9 boards, 2,122 listings, 0 failures. Full scan took 53 s. Amplitude gone (404), Target and Visa rate limited (429) |
| 13 Dec 2026 | 2.5 | 3 new tests failed before and pass after. Full suite 2,057 pass, 0 fail, 6 skipped |
| 13 Dec 2026 | 3.7 | Real HTTPS signal accepted. Withheld when feeds are stale. Not yet tested with a real check-in service |
| 13 Dec 2026 | 4.1, 4.2 | With a start date: eligible 7 to 10, to check 142 to 56 |
| 14 Dec 2026 | Review fixes | 24 of 30 new checks failed before, 30 of 30 pass after. Full suite 2,099 pass, 0 fail, 6 skipped |
| 14 Dec 2026 | Review fixes | Trial merge with PR #9 (`843d719`): no conflicts, 2,197 pass, 0 fail |
| 14 Dec 2026 | Review fixes | 0 changed decisions across 14,509 real jobs. Live check held back a new London role |
| 14 Dec 2026 | Closed jobs | Checked against 92 live boards on a copy: 11,771 saved jobs, 166 gone, 0 good matches affected. 6 of 8 sampled pages are clearly closed, 2 do not say |
| 14 Dec 2026 | Second round | 10 of 13 new tests failed before, 13 pass after. Full suite 2,112 pass, 0 fail. Trial merge with PR #9: no conflicts, 0 fail |
| 14 Dec 2026 | CI | `df3aadb` passed |

**Older tests changed on purpose:**

- `test_priority_prepare.py`: expected alerts for US jobs. The applicant in that test now accepts US work.
- `test_launch_roletrail.py`: used a setting macOS does not have. It now connects to the port, which proves the same thing.
- `conftest.py`: the suite no longer reads the owner's `.env`, `jobfinder.yml` or saved preferences.
- `test_monitor_guardrails.py`: expected an alert for a job with no location. It now waits for review.

**Earlier limit, now fixed:** the last check before sending used only title and location. It now needs a full check of the latest snapshot.
