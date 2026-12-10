# RoleTrail on Windows

Use **Start RoleTrail.cmd** in the project folder to open the full local application. The launcher starts the same FastAPI server, SQLite database and interface as the command line. It opens Microsoft Edge or Google Chrome in an app window. If neither can be launched, it uses the default browser or prints a local address.

## First launch

1. Install Python 3.13 or 3.12 on a personal Windows computer. Download the [clean source](https://github.com/Rahul21sai/Job-pipeline/tree/wp2-roletrail) and **extract** it to a short, private, writable path. Use an existing checkout if it already holds your data. Keep it outside synced or shared folders.
2. Double-click **Start RoleTrail.cmd**. For a new installation, read the prompt and enter **y** to let Python create the local `.venv` and install the packages listed in `requirements.txt`. This step needs internet access unless pip is configured to use local packages. No administrator rights, paid API keys or messaging accounts are required.
3. Leave the terminal open. The window opens after the application starts listening on [127.0.0.1:8765](http://127.0.0.1:8765). Select **Preferences**, then review a public link in [Sources](http://127.0.0.1:8765/connections) or import a saved [Jobs in BLR page](http://127.0.0.1:8765/jobs/import). A fresh installation starts with your own empty history.
4. To stop the service, press **Ctrl+C** in the terminal. Closing just the browser window keeps the server running. You can reopen it at the local address while that terminal is active.

After updating an existing checkout, stop the running app and double-click **Start RoleTrail.cmd** again. The launcher checks each dependency in the updated requirements against the existing environment. Enter **y** when prompted to install missing or incompatible packages, including ReportLab for résumé PDFs. It never automatically updates the application, scans jobs, enables providers or sends messages. A RoleTrail app window uses the browser's existing profile. Avoid shared computers. Local processes can access this single-user service without a login.

## Troubleshooting

- **Port in use.** A second launch stops without opening the service already using port 8765. Verify the original terminal or close the conflicting process you control. For a different local port, run `.\.venv\Scripts\python.exe jf.py serve --port 8766` from the project directory and open its printed URL.
- **Existing environment fails.** If you moved the project, stop the server, rename the old `.venv` and start again. Do not move or remove your database, private files or configuration. For a manual installation, see the [setup instructions](../README.md#start-on-windows).
- **Offline installation.** Stage a complete wheel folder on a connected computer running the matching Windows architecture and Python version. In the project folder, run `py -3.13 -m pip download --only-binary=:all: -r requirements.txt -d C:\RoleTrailWheels`. Transfer the wheels to the offline computer. In PowerShell, run `py -3.13 -m venv .venv`, then `.\.venv\Scripts\python.exe -m pip install --no-index --find-links C:\RoleTrailWheels -r requirements.txt`. Open the launcher. If it requests another install, decline and check the installed versions.
- **Optional integrations.** Open **Account setup** in the workspace sidebar to configure an account. Review the [account setup guide](connector-setup.md) for provider requirements, the [inbox guide](inbox.md) for collecting leads, and the [owner connections guide](connections.md) for delivery and sync.
