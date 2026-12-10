# RoleTrail application assistant

Use this local Chrome or Edge extension to copy candidate contact details from a prepared RoleTrail job into blank, individually reviewed fields on a supported employer application. The fields are first name, last name, full name, email, phone, LinkedIn profile, GitHub profile, portfolio and city.

## Install

1. On RoleTrail’s **Autofill** screen, download and extract the extension ZIP. In a source checkout, you can use `tools/apply-assist/extension` directly.
2. Open the browser’s Extensions page, enable **Developer mode** and choose **Load unpacked**. Select the folder containing `manifest.json`.
3. Pin **RoleTrail Application Assistant** to your toolbar.

## Use prepared details

1. Open the job’s **Autofill** screen in your local RoleTrail app. Review the candidate details and prepare them for that job.
2. Open the extension on the RoleTrail tab and click **Use prepared application**. Check the employer’s address and the job title and company displayed by the extension. Click **Open employer application**.
3. Open the extension again in the employer tab and click **Preview**. Check each proposed value and select the fields you want to fill.
4. Click **Fill reviewed fields** and check the form. Attach your chosen tailored PDF, answer the remaining questions and submit on the employer page. Record the application in RoleTrail after you confirm submission.

You can also open a supported employer form directly, type your details into the extension and follow the same preview and selection steps. The employer may save edits as you fill. Removing prepared details from the extension leaves the employer form as you see it.

## Supported forms

| Employer host | Posting path |
|---|---|
| boards.greenhouse.io, boards.eu.greenhouse.io, job-boards.greenhouse.io, job-boards.eu.greenhouse.io | `/company/jobs/numeric-id` |
| jobs.lever.co, jobs.eu.lever.co | `/company/posting-uuid/apply` |
| jobs.ashbyhq.com | `/company/posting-uuid/application` |

The assistant checks exact English field labels on a single visible form with both a name field and an email field. It skips populated, hidden, disabled, ambiguous and unsupported controls. Review the remaining fields personally, including dropdowns, location suggestions, uploads, consent and screening questions. If a supported posting redirects, shows a sign-in screen or uses a different form layout, enter the details directly. Use RoleTrail’s manual handoff for Workday, LinkedIn, Naukri, embedded forms and employer custom domains.

## Data handling

Prepared details can be read only on an HTTP RoleTrail Autofill page at a loopback address (`127.0.0.1`, `localhost` or `[::1]`). The extension stores them in browser session memory for the exact employer tab and posting you open. Access expires at the time set by RoleTrail. **Forget prepared details** removes the extension’s copy. Manually entered details last for the current popup. The extension uses no network requests, persistent profile, background process or host permissions. It does not upload files or submit applications.

## Offline verification

Run `node --test tools/apply-assist/tests/*.mjs` from the repository root with Node 18 or newer. The native DOM test runs on a local fixture and requires Chromium. Set `CHROMIUM` to its executable path if it is not detected. Tests do not change any live applications.
