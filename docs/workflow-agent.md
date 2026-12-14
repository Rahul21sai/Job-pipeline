# From a saved job to an employer form

For a backend, SDE or applied AI search, start with the saved posting. Check the employer, role level, location and experience evidence, then review the résumé for that particular role. The candidate controls which contact information reaches the employer and records the outcome after submitting.

```mermaid
flowchart TD
  J["Saved vacancy"] --> A["Local workflow agent"]
  A --> R["Review evidence and résumé"]
  J --> P["One-job application packet"]
  C["Local candidate profile"] --> P
  P --> S["Stage packet in browser"]
  S --> V["Preview matching employer form"]
  V --> F["Fill reviewed fields"]
  R --> H["Candidate reviews and authorizes submission"]
  F --> H
  H --> T["Record confirmed application"]
```

The [agent team](agent-team.md) coordinates eight specialists and records review-cycle results. The sequence below describes the employer web-form path. Email applications have a separate reviewed flow when the employer explicitly provides an application mailbox.

## What crosses each boundary

| Step | What RoleTrail can do | What the candidate controls |
| --- | --- | --- |
| Choose a job | Show stored posting data and its employer link. | Confirm the opening is current and assess eligibility or missing evidence. |
| Prepare a résumé | The résumé workspace uses the selected job and private master to prepare a version for review. The studio selects evidence from the master text locally and checks page fit before PDF export. | Verify claims, choose the exact file and attach it to the employer form. |
| Prepare contact details | Build a packet for one selected vacancy from the local candidate profile. | Review which details to share and stage the packet explicitly. |
| Preview and fill | Inspect a supported top-level form and report each recognized field. Fill only eligible blank fields after preview. | Check the employer, field statuses and final page values. A site may save changes as soon as a field is filled. |
| Submit and track | The tracker records an application and its résumé when the candidate confirms the submission. | Complete screening answers, consent and attachments. Submit manually by default or approve one supported Lever attempt. Verify the result. |

## Pick up a job later

Open **/agent** and choose a recent job, or open a specific job from the catalog. Starting a workflow saves the posting to the shortlist. The agent records the posting key and timestamps in SQLite, resolves known aliases for the same vacancy and reads résumé versions and application records when you return. For an inactive posting it directs you to review the source. For an active saved posting it can create a first draft from your last saved master and the captured job description after you confirm. Missing source text or a missing master sends you to the résumé studio. Approve the current draft there. After packet preparation it points to submission review. This timestamp survives browser restart and records only preparation. Open Autofill again to issue a fresh packet if you still need one. After a recorded submission, the agent offers the application record or follow-up.

The command box recognizes listed actions and short phrases such as “What should I do next?” Collection, research, outreach, alerts and tracker commands open the corresponding workspace. Opening a scan or message workspace leaves the decision to run or send there.

## Browser handoff

On Windows, download the extension ZIP from Autofill, extract it, then enable **Developer mode** and use **Load unpacked** in Edge or Chrome. Select the extracted folder containing `manifest.json`. A source checkout also supplies `tools/apply-assist/extension`. The supported hosts are Greenhouse, Lever and Ashby on specific posting routes. Lever and Ashby need their application view open. Embedded widgets, company-branded domains and unfamiliar form layouts can require manual entry. See the [extension guide](../tools/apply-assist/README.md) for the accepted URLs.

Open **/autofill** to save any combination of first, last and full name, email, phone, city, LinkedIn, GitHub and portfolio. On **/autofill?job=…**, prepare the packet, inspect the values, then open the extension on that same local tab. Stage the selected packet, open its employer application and reopen the extension on the employer tab. RoleTrail issues a ten-minute packet. The extension stores it in browser-session memory for the new employer tab and checks the exact destination URL. Prepare another packet after expiry or a browser restart.

A closed, expired, rejected or identity-disputed catalog entry cannot produce a packet. For a supported posting, RoleTrail checks the recorded source family, employer tenant and requisition against the destination. The saved profile stays in the local SQLite database until you edit it. Clearing a profile field and saving removes that entry. Protect copies of the database as personal data.

The popup previews the top-level document. On fill it checks the active job page, targets the document that was previewed and rechecks field eligibility. An existing field value, ambiguous label or missing control can produce a partial fill. Check the individual statuses and finish remaining fields on the employer page. After navigation or a reload, preview the form again. The employer owns any values already entered.

### Optional one-time submission on Lever

Contact autofill alone cannot submit. To use the optional local Lever route, approve the latest résumé in Studio and prepare the single-use Lever packet in Autofill. Complete the form on the employer page, including screening answers and consent choices. Attach the exact approved PDF yourself.

Open the extension and choose **Review completed form**. Check the company, role, destination, answers and file. Confirm the checkbox and choose **Submit application once** only when you want to submit. A changed form, changed PDF or expired review requires another check. Unsupported forms stay manual.

Review the employer confirmation and return to Autofill. An attempted submission remains pending until you verify the outcome. Leave an uncertain attempt pending and check the application portal or confirmation email before trying another route. The manager, screening specialist and review cycle cannot approve a portal attempt.

## Developer map

| Contract | Implementation |
| --- | --- |
| Agent state and commands | `jobfinder/workflow_agent.py` serves `GET /api/agent/state` and `POST /api/agent/command`. State combines catalog, résumé, workbench and tracker evidence with the local `workflow_runs` table. |
| Candidate and job review | `jobfinder/autofill_screen.py` serves `/autofill`. The page exposes a prepared packet through the `roletrail-autofill-packet` JSON element on the selected local page. |
| Profile and preparation | `jobfinder/autofill.py` serves `GET/POST /api/autofill/profile` and `POST /api/autofill/packet`. The `autofill_profile` table holds approved fields. The separate `autofill_prepared` table records only job identity and preparation time. |
| Browser transfer | `tools/apply-assist/extension/packet.mjs` validates schema `roletrail.autofill.v1`, job identity, expiry, destination and field values. |
| Single-use Lever attempt | `jobfinder/portal.py` prepares, reserves and reconciles local attempts. `portal.mjs` verifies the approved PDF and reviewed form before requesting one native submission. |
| Employer form | `popup.mjs` coordinates user actions. `assist.mjs` validates supported application routes and inspects or fills visible controls. |

## Verification

Run `python -m pytest tests/test_workflow_agent.py tests/test_agent_screen.py tests/test_autofill.py tests/test_autofill_screen.py tests/test_workflow_to_autofill.py -q` for the agent, profile, posting eligibility, staging screen and handoff. The integration fixture follows a synthetic backend job into the tracker and checks a real server packet against the validator from the downloadable extension ZIP. Run `node --test tools/apply-assist/tests/*.mjs` for extension policy, popup behavior and fixture DOM coverage. The DOM test needs Chromium. A passing fixture demonstrates the exercised form and label shapes. A live employer may change labels, embed a third-party form or use a custom control. Actual submission and the employer’s receipt remain separate evidence.

On 10 December 2026 we inspected the [Zencore application on Lever](https://jobs.lever.co/zencore/abf5abec-66fb-4356-85b0-ae07b59fe695/apply) read-only. The full-name and email labels used the required-field marker `✱`. Phone, LinkedIn, GitHub and portfolio had directly associated labels. Current location used an interactive lookup. The browser fixture exercises the observed label shapes using fictional details. No fields were changed on the employer site.

See the [Windows workbench guide](workbench.md), [résumé workspace](resume-workspace.md) and [application tracker](application-tracker.md) for the underlying workflows.
