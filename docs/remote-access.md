# Local dashboard access

Start the dashboard on the computer that holds your private job-search files.

```bash
python jf.py serve
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765) on that computer. The dashboard is designed for a single local user. It has no built-in login and can read or modify application history, research, and local résumé files.

For remote use, keep the app bound to loopback. Use a private authenticated access layer that verifies your identity before forwarding any request. Check from a signed-out device that the app rejects access before connecting your private data. Keep the service off public routes until you have verified that access control.

A local scheduled scan runs only while the host is awake. See the [workbench guide](workbench.md) for scheduled scanning and the [email guide](email-digest.md) for digest delivery to your own mailbox.
