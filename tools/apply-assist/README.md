# Application assistant

A local Chromium extension for the final step between a reviewed application packet and an employer form. It can fill a blank first name, last name, full name, email and phone number. You supply each value. The extension never clicks Submit, uploads a document, modifies checkboxes or answers screening questions. It requires no account, saved profile, API key or server.

## Use it

1. Open Chrome or Edge's Extensions page, turn on **Developer mode**, choose **Load unpacked**, and select this project's `tools/apply-assist/extension` folder.
2. Open a verified employer's application link in its own tab. Greenhouse can display the form below its job description. On Lever or Ashby, first open the **Apply** or **Application** view.
3. Open the extension from the toolbar. Check the displayed host. Enter the contact details you want to use, click **Preview**, and review the field statuses. Only entries marked **ready** can be filled.
4. Click **Fill reviewed fields**. Check the result on the page. Select the exact tailored PDF, answer outstanding questions, and submit personally. Record a confirmed submission in the tracker with the correct job and resume version. Preparing or prefilling an application never counts as an application.
5. Closing the popup discards the entered details. The employer page retains values inserted into the form. Some forms save edits while you work.

## Coverage

| Host | Accepted page |
|---|---|
| boards.greenhouse.io, job-boards.greenhouse.io, job-boards.eu.greenhouse.io | /company/jobs/numeric-id |
| jobs.lever.co, jobs.eu.lever.co | /company/posting-uuid/apply |
| jobs.ashbyhq.com | /company/posting-uuid/application |

Only the page you explicitly open in the top-level tab is eligible. Embedded forms, custom domains, unrecognized routes, multiple candidate forms, localized/unknown labels, duplicate fields, readonly/disabled fields, and unsupported controls receive no fill. The extension uses exact English labels and requires both an email field and a name field on the same form. Certain real forms will need manual completion. Input and change events are delivered so the site's own controls can react. The employer owns its page's behavior. The helper has no background process, ongoing host access, data storage or fetch logic. It does not run on LinkedIn or Naukri.

## Offline verification

Run `node --test tools/apply-assist/tests/*.mjs` from the repository root. The URL, permissions, popup workflow and isolated form tests need Node 18 or newer. The real DOM test uses a local HTML fixture and an installed Chromium binary. Set the `CHROMIUM` environment variable to the full executable path if automatic detection is unavailable. No live application is submitted or changed by the test.
