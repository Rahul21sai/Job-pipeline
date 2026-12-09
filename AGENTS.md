# RoleTrail contributor map

- Start with [the architecture](docs/architecture.md), [the private job hunt workflow](docs/workbench.md) and [README](README.md) for purpose and setup.
- See [CONTRIBUTING](CONTRIBUTING.md) for offline tests, deterministic eligibility and keeping the UI thin.
- Public discovery, identity and ranking live under `jobfinder/discover`, `eligibility.py` and `market.py`.
- The app and all its data are local by default. See [remote access](docs/remote-access.md) before changing the binding.
- The model proposes résumé text. Keep the six checks and test changes on fixtures. Never change personal master files to make a test pass.
- Use [application tracking](docs/application-tracker.md), [owner mail](docs/email-digest.md) and [first detection](docs/priority-watch.md) for interfaces and receipt semantics.
- Keep dashboards offline-capable, responsive and plain-language. Use shared pipeline functions in CLI and HTTP entry points.
- Keep private lists, personal mail, contact rows, owner credentials, tailored PDFs and local databases out of Git.
