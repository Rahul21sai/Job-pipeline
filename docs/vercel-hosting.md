# Private RoleTrail on Vercel

This deployment serves the existing FastAPI dashboard from the repository root.
It fetches real employer data; it does not load the fictional static example.
Provisioning and a successful live smoke test are required before treating any
deployment as operational. This guide describes the deployment contract, not an
assertion that a particular Vercel project has been deployed.

## Runtime and storage

| Component | Hosted behavior |
| --- | --- |
| Dashboard | Existing Home/Discover screens based on the Stitch reference, with saved application data |
| Owner access | Vercel Authentication protects **All Deployments**, including the production domain |
| Database | One remote Turso **libSQL** primary; local SQLite stays the default outside hosted mode |
| Profiles, saved jobs, résumé versions, tracker, source and task receipts | Durable database rows |
| Connector credentials | Database values encrypted with a separate `JF_CREDENTIALS_KEY` |
| Generated LaTeX artifacts and prepared-file downloads | Immutable private Vercel Blob objects with database metadata and content verification |
| Résumé Studio PDF | Generated from the durable reviewed version using ReportLab |
| Public collection | Awaited HTTP request; daily Vercel cron and manual scans, with durable leases and receipts |

`/tmp` is temporary working space only. No hosted database falls back to a local
file. The compatibility adapter preserves SQLite SQL and namespaces the vault
and priority-watch tables in the remote database. A successful write is committed
before returning to the browser. Missing storage or access configuration closes
the workspace with an error instead of presenting an empty fictional account.

## Provision and deploy

1. Create a Vercel project linked to `Rahul21sai/Job-pipeline`, with repository
   root as the Root Directory and **FastAPI** as the framework. `app.py` is the
   entrypoint. Do not choose `examples/vercel-preview`.
2. Set Deployment Protection to **Vercel Authentication → All Deployments**.
   Verify the production domain and generated deployment URLs both require
   sign-in. Do not enable public deployment exceptions or public share links for
   this private workspace. The app trusts this verified platform boundary; its
   environment acknowledgment cannot configure Vercel protection by itself.
3. Provision a dedicated Turso libSQL database near the Vercel function region.
   Use its remote database URL and scoped auth token. The newer incompatible
   Turso engine is not this adapter's target. Use a separate database for preview
   testing; never point unreviewed preview code at production credentials.
4. Connect a **private** Vercel Blob store to the project. Keep the generated
   read/write token in Vercel environment settings. Public Blob stores are not
   suitable for personal résumés.
5. Add the environment settings below. Keep secret values out of Git, chat,
   command history and screenshots. Generate the encryption key and cron secret
   once through a trusted secrets workflow; preserve the encryption key when
   redeploying. Replacing it without re-encrypting credentials makes them unreadable.
6. Deploy a protected preview, test it with its separate database, then deploy
   production from the reviewed commit. The Python runtime is pinned to 3.13;
   `vercel.json` declares the 300-second function ceiling and one daily cron.

| Environment variable | Value or purpose |
| --- | --- |
| `JF_HOSTED` | `1`; the Vercel entrypoint also enforces it when `VERCEL=1` |
| `JF_AUTH_MODE` | `vercel` |
| `JF_VERCEL_PROTECTION` | `all`, set only after verifying the actual project protection setting |
| `JF_ALLOWED_ORIGINS` | Optional additional exact HTTPS origins, comma-separated; no wildcards or paths |
| `TURSO_DATABASE_URL` | Dedicated remote libSQL URL |
| `TURSO_AUTH_TOKEN` | Dedicated database auth token |
| `JF_CREDENTIALS_KEY` | Fernet encryption key for saved connector credentials |
| `BLOB_READ_WRITE_TOKEN` | Project-connected private Blob credential |
| `CRON_SECRET` | Random secret with at least 32 characters; Vercel supplies it as the cron Bearer token |

The exact `VERCEL_URL`, `VERCEL_BRANCH_URL` and
`VERCEL_PROJECT_PRODUCTION_URL` values supplied by Vercel are also accepted as
HTTPS origins. Request headers do not add trusted origins or authenticate users.
Local `.env` files are ignored in hosted mode. Deployment environment values
take precedence over UI-managed connector settings there.

## Real data and refresh behavior

The initial bounded hosted collector checks these official feeds:

- HackerRank — Greenhouse
- Observe.AI — Greenhouse
- G2 — Ashby

Every scan fetches fresh postings, descriptions, employer links and stable IDs.
The checked-in board registry is discovery metadata, never current job data.
Only these three boards are advertised as hosted scan coverage. Additional
boards need an explicit bounded adapter configuration and verification before
expanding this pilot. Local discovery retains its broader source set.

The daily cron is `30 1 * * *` UTC, nominally 7:00 a.m. India time; Hobby cron
execution may vary within the scheduled hour. **Run a scan** refreshes the same
sources immediately. Both paths await completion. Each board has independent
success/failure receipts. Partial failures retain old jobs, and disappearance
alone never claims a posting closed. Dates show when RoleTrail observed a job;
they do not invent employer publication dates.

The network budget is 35 seconds, with streamed response and row limits. The
whole collection budget is 210 seconds with a fenced lease; writes use short
transactions. An interrupted request cannot overwrite a newer claim. UI task
status is stored in the database and marks an expired unfinished run as
interrupted. Real deployment latency still needs verification with the selected
database region.

## Workflow boundaries

Upload or paste a factual master in **Résumé Studio**, choose a saved vacancy,
review a draft, approve it and download its PDF. This flow requires no paid model
key. Saved roles, preferences, intake previews, résumé versions and application
records use the remote database.

The legacy LaTeX workbench remains a local workflow requiring a private master,
model key and compiler. The hosted page directs users to Résumé Studio and its
legacy API returns a clear setup response; it does not pretend that a failed
compile completed. Desktop Gmail OAuth is also local-only. A hosted Gmail flow
needs a separately registered Web OAuth client and HTTPS callback. Other
provider-backed intake, messaging and sync require their corresponding account
settings and explicit user actions. Hosting does not authorize messages or
applications to be sent automatically.

The browser extension currently trusts loopback dashboard addresses; the hosted
platform retains reviewed application links and packet preparation, while direct
extension filling requires the local app. Multi-user sign-up, per-user tenancy,
continuous full-market crawling and a hosted LaTeX worker are separate work.

## Verify before production use

1. Signed out, request `/`, `/api/status`, `/api/jobs`, `/api/profile`, résumé,
   tracker/export and PDF routes. Vercel must require sign-in before any data.
2. Signed in, `/api/health` must report `ready` with `storage: libsql`.
3. Run a source scan. Check actual employer links, current observation times,
   non-fictional rows, and source receipts. Repeat it and verify deduplication.
4. Save a role, update preferences and create a résumé draft. Start a new
   deployment/instance and verify those same records and approved PDF downloads.
5. Check that an invalid cron secret receives 401; the valid daily invocation
   leaves a completed or explicitly partial receipt. Verify Cron and protection
   behavior in the actual Vercel project before relying on the schedule.
6. Confirm the private Blob access setting, isolated preview database, and
   encrypted connector values. Ensure no personal local files were bundled;
   `.vercelignore` excludes them and the static demo.

Run the offline suite with `python -m pytest tests -q` and `ruff check .`.
`tests/test_hosted_database.py` includes a gated real-remote integration test;
use its dedicated test database variables rather than production credentials.

Conservative locks for external messaging/sync are stored in
`jf_operation_locks`. They are normally released in `finally`. If an invocation
dies, inspect its external receipt before releasing the exact recorded owner
with `database.release_operation_lock(name, owner)`. They do not expire
automatically because retrying an uncertain external send can duplicate it.
Public board scans have their own bounded, fenced recovery.

References: [Vercel FastAPI](https://vercel.com/docs/frameworks/backend/fastapi),
[production protection](https://vercel.com/changelog/protect-production-deployments-for-free-on-every-plan),
[function duration](https://vercel.com/docs/functions/configuring-functions/duration),
[Turso Python](https://docs.turso.tech/sdk/python/reference).
