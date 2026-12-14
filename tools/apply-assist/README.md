# RoleTrail application assistant

Use this local Chrome or Edge extension to save a public job for review in RoleTrail or to fill selected contact fields on a supported employer application. V1 also supports an optional, one-time submission on compatible Lever forms after you approve the specific job, attached PDF and completed form.

## Install

1. On RoleTrail’s **Autofill** screen, download and extract the extension ZIP. In a source checkout, you can use `tools/apply-assist/extension` directly.
2. Open the browser’s Extensions page, enable **Developer mode** and choose **Load unpacked**. Select the folder containing `manifest.json`.
3. Pin **RoleTrail Application Assistant** to your toolbar.

## Capture a job

1. Open a public job listing. In the extension, choose **Capture a job** and **Read this posting**. This works on supported posting URLs from Greenhouse, Lever, Ashby, Workday and Amazon. If the page is unsupported or parsing fails, use **Enter manually**.
2. Check the public link, posting ID, employer, role, location and description. Remove private information. The description is limited to 3,000 characters. Choose **Copy for RoleTrail**. If the browser blocks clipboard access, copy the selected text manually.
3. Choose **Open local import** for the default local port 8765, or open **Autofill → Capture a job** in your local workspace. Paste and click **Preview details**. You can also paste a plain job description and enter the link and details yourself.
4. Check the details and choose **Save research link**. This saves only the public link, role and employer in Research. For recognised employer postings, verify the details on the original page, confirm and select **Add verified snapshot**. This adds the location and description to a new job in **All jobs**. Existing jobs keep their earlier details. For other links, verify the official employer posting through the Research inbox.

Capture runs on the active tab only when you ask. The extension reads visible posting text outside form controls. The clipboard copy remains accessible to other apps until you replace it. No job data is sent to RoleTrail until you save it in the local workspace.

## Use prepared details

1. Open the job’s **Autofill** screen in your local RoleTrail app. Review the candidate details and prepare them for that job.
2. Open the extension on the RoleTrail tab and click **Use prepared application**. Check the employer’s address and the job title and company displayed by the extension. Click **Open employer application**.
3. Open the extension again in the employer tab and click **Preview**. Check each proposed value and its source. Use **Edit** for a one-time correction, then preview again. Edits clear previous selections and last only in the current popup. Select the fields you want to fill.
4. Click **Fill reviewed fields** and check the form. Attach your chosen tailored PDF, answer the remaining questions and submit on the employer page. Record the application in RoleTrail after you confirm submission.

You can also open a supported employer form directly, type your details into the extension and follow the same preview and selection steps. The employer may save edits as you fill. Removing prepared details from the extension leaves the employer form as you see it.

## Optional one-time submission

The default is manual. Use the optional flow only when the employer permits application assistance. The extension never applies in bulk. It does not decide screening answers, attach files or give consent on your behalf.

1. On a supported Lever job, approve the latest résumé in RoleTrail and download that exact PDF. Save your contact fields in **Autofill**. Under **One-time submission**, check **Enable one submission for this Lever job** and click **Prepare autofill**. Leave the original local Autofill tab open.
2. Use **Use prepared application** and **Open employer application** in the extension. On the employer tab, select the contact fields to fill. Finish any remaining questions and consent choices on the employer page. Attach the approved PDF yourself. The employer may upload your file as soon as you select it.
3. Reopen the extension on that employer tab. Choose **Review completed form**. Confirm the employer, role, URL, visible answers, consent choices and verified attachment. The review expires after 90 seconds or when the original ten-minute handoff expires, whichever comes first.
4. Only when ready, check the approval box and click **Submit application once**. The extension rechecks the form, reserves one attempt with RoleTrail and asks the browser to submit the reviewed form. Closing the popup or losing a connection can leave an attempt pending.
5. Check the employer page and receipt. Return to **Autofill**, click **Refresh status** if needed, select the verified outcome and choose **Record result**. A request to submit is not proof of acceptance. Leave uncertain attempts pending until you verify what happened. Only clear an attempt as unsent when you are sure. There is no automatic retry.

The extension requires an exact supported Lever URL and one native single-step form with a multipart POST to that same URL, standard name, email and résumé fields, and one enabled submit button. The attached PDF must match the approved bytes. Employer variants using a different destination, sign-in, CAPTCHA, custom widgets or unsupported controls need manual review and submission. Other portals remain contact-only or manual. If blocked before an attempt, select **Cancel preparation** in Autofill and complete the application directly. Never repeat an uncertain attempt manually.

**Compatibility note.** The public Lever form we inspected had a scripted Submit button and hCaptcha. It stays manual even though its contact fields and upload look standard. We verified the one-time path using an offline browser fixture. We have yet to confirm a compatible live employer form.

## Supported forms

Supported fields are first name, last name, full name, email, phone, LinkedIn profile, GitHub profile, portfolio and city.

| Employer host | Posting path |
|---|---|
| boards.greenhouse.io, boards.eu.greenhouse.io, job-boards.greenhouse.io, job-boards.eu.greenhouse.io | `/company/jobs/numeric-id` |
| jobs.lever.co, jobs.eu.lever.co | `/company/posting-uuid/apply` |
| jobs.ashbyhq.com | `/company/posting-uuid/application` |

The assistant checks exact English field labels on a single visible form with both a name field and an email field. It skips populated, hidden, disabled, ambiguous and unsupported controls. Review the remaining fields personally, including dropdowns, location suggestions, uploads, consent and screening questions. If a supported posting redirects, shows a sign-in screen or uses a different form layout, enter the details directly. Use RoleTrail’s manual handoff for Workday, LinkedIn, Naukri, embedded forms and employer custom domains.

## Data handling

Prepared details can be read only on an HTTP RoleTrail Autofill page at a loopback address (`127.0.0.1`, `localhost` or `[::1]`). The extension stores them in browser session memory for the exact employer tab and posting you open. Access expires at the time set by RoleTrail. **Forget prepared details** removes the extension’s copy. Manually entered details last for the current popup. The extension requests no persistent host permissions and has no background process. On a separately approved one-time submission, the original local tab sends RoleTrail the role, employer URL, version, expiry and SHA-256 fingerprints of the PDF and form. The popup displays visible fields for review. Raw employer answers and file bytes are excluded from this reservation. The employer receives the completed application through its own native form. RoleTrail records an attempt separately from a confirmed application.

## Offline verification

Run `node --test tools/apply-assist/tests/*.mjs` from the repository root with Node 18 or newer. The native DOM test runs on a local fixture and requires Chromium. Set `CHROMIUM` to its executable path if it is not detected. The submission fixture also needs Python Playwright. Set `PYTHON` to the interpreter with Playwright if needed. Chromium runs offline with all requests intercepted. The fixture verifies one native form POST and rejection of invalid, changed or repeated attempts. Tests do not change any live applications.
