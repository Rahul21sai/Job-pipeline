# RoleTrail on Windows

Use **Start RoleTrail.cmd** in the project folder to open the full local application. The launcher starts the same FastAPI server, SQLite database and interface as the command line. The Windows launcher opens the default browser and prints the local address. No Docker service is needed. Open the workspace status address printed by the terminal to verify the local server and SQLite database.

For unattended hourly checks after sign-in, use the [Windows sign-in installer](source-coverage.md#windows-sign-in) after first launch. Once installed, **Start RoleTrail.cmd** opens the supervised dashboard. Closing that tab leaves the collectors running.

## First launch

1. Install Python 3.13 or 3.12 on a personal Windows computer. Download the [clean source](https://github.com/Rahul21sai/Job-pipeline/tree/main) and **extract** it to a short, private, writable path. Use an existing checkout if it already holds your data. Keep it outside synced or shared folders.
2. Double-click **Start RoleTrail.cmd**. For a new installation, read the prompt and enter **y** to let Python create the local `.venv` and install the packages listed in `requirements.txt`. This step needs internet access unless pip is configured to use local packages. No administrator rights, paid API keys or messaging accounts are required.
3. Leave the terminal open. The window opens after the application starts listening on [127.0.0.1:8765](http://127.0.0.1:8765). Select **Preferences**, then review a public link in [Sources](http://127.0.0.1:8765/connections) or import a saved [Jobs in BLR page](http://127.0.0.1:8765/jobs/import). A fresh installation starts with your own empty history.
4. To stop the service, press **Ctrl+C** in the terminal. Closing just the browser window keeps the server running. You can reopen it at the local address while that terminal is active.

After updating an existing checkout, stop the running app and double-click **Start RoleTrail.cmd** again. The launcher checks each dependency in the updated requirements against the existing environment. Enter **y** when prompted to install missing or incompatible packages, including ReportLab for résumé PDFs. It never automatically updates the application, scans jobs, enables providers or sends messages. RoleTrail uses the default browser profile. Avoid shared computers. Local processes can access this single-user service without a login.

## Troubleshooting

- **Port in use.** If a RoleTrail terminal is still active, use the URL it printed. Otherwise the launcher tries 8765, then 8766, then a port allocated by the operating system. It opens the browser only after its own server starts. Keep the new port in any copied URLs, including monitor links that show the default port. Browser preferences are separate by port. The project database remains the same.
- **Existing installation.** After the one-time setup use the launcher in the installed folder. If you have the portable port fix, extract it together and run **Open RoleTrail.cmd**. It uses the existing environment and database. Its duplicate-start check applies to this updated launcher. It cannot identify an older server that was started without the lock.
- **Existing environment fails.** If you moved the project, stop the server, rename the old `.venv` and start again. Do not move or remove your database, private files or configuration. For a manual installation, see the [setup instructions](../README.md#start-on-windows).
- **Offline installation.** Stage a complete wheel folder on a connected computer running the matching Windows architecture and Python version. In the project folder, run `py -3.13 -m pip download --only-binary=:all: -r requirements.txt -d C:\RoleTrailWheels`. Transfer the wheels to the offline computer. In PowerShell, run `py -3.13 -m venv .venv`, then `.\.venv\Scripts\python.exe -m pip install --no-index --find-links C:\RoleTrailWheels -r requirements.txt`. Open the launcher. If it requests another install, decline and check the installed versions.
- **Optional integrations.** Open **Account setup** in the workspace sidebar to configure an account. Review the [account setup guide](connector-setup.md) for provider requirements, the [inbox guide](inbox.md) for collecting leads, and the [owner connections guide](connections.md) for delivery and sync.
