# Contributing

Use a project virtual environment. On Windows run `.\setup.ps1`. On Linux use `python -m venv .venv`, activate it and install `requirements.txt`. The CLI runs directly from the repository root.

## Tests

Run `python -m pytest tests/ -q` from the project environment. The suite uses synthetic candidate information, isolated databases and offline fixtures. It must run without a private résumé, credentials, employer network or paid API. For the browser assistant use `node --test tools/apply-assist/tests/*.mjs`. To include the DOM test, set `CHROMIUM` to a Chrome/Chromium executable that supports `--headless --dump-dom`. CI runs the Python tests on Windows and Linux and includes the browser test on Linux.

## Implementation choices

- Share discovery, eligibility and tailoring functions between the CLI and dashboard. A result should have the same meaning through both interfaces.
- Keep observation times, employer publication times and true submissions distinct. A saved research link is never proof of an application.
- Keep numeric eligibility calculations deterministic. Use confirmed professional employment dates. If a source omits experience or residence requirements, preserve the uncertainty.
- Add source adapter tests for normal responses, empty results and errors. An unavailable board must appear as an unsuccessful check.
- Verify résumé changes against applicant-approved material and check text that was actually rendered in the PDF. Use the synthetic fixture for tests.
- Keep personal settings, mail, databases, résumé versions, application receipts and credentials outside published changes. Review the staged diff before pushing.

See the [architecture and decisions](docs/job-search-plan.md), [workbench](docs/workbench.md) and [privacy guide](docs/privacy.md).
