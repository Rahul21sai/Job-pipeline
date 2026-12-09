# Local dashboard access

Start the dashboard on the computer that holds your private job-search files.

```bash
python jf.py serve
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765) directly on that computer. The dashboard is designed for a single local user. It has no built-in login and can read or modify application history, research, and local résumé files. `jf.py serve` accepts loopback addresses only. For IPv6, use `python jf.py serve --host ::1` and open `http://[::1]:8765`.

For remote use, keep RoleTrail bound to loopback. Put it behind a private HTTPS reverse proxy that authenticates your account on every route, including `/api`. Have the proxy connect to the loopback listener, preserve the browser's `Host`, and set `X-Forwarded-Proto: https` itself. Configure the proxy to replace incoming forwarded headers. RoleTrail accepts an exact HTTPS origin you select, including a port if it differs from 443. Add the origin to your private `.env` and restart RoleTrail.

```dotenv
JF_ALLOWED_ORIGINS=https://your-private-dashboard.example
```

Use the browser's origin with no path or trailing slash. The origin setting permits host names and supplies no authentication. From a signed-out device, verify that the proxy blocks both the dashboard and `/api/tracker/export.csv` before adding real data. Keep the proxy private and use one authenticated host per owner workspace.

Workbench previews PDFs from that checkout's `output/` directory. If you generated a PDF with a custom CLI output path, open it from disk or attach the actual submitted PDF in the tracker.

A local scheduled scan runs only while the host is awake. See the [workbench guide](workbench.md) for scheduled scanning and the [email guide](email-digest.md) for digest delivery to your own mailbox.
