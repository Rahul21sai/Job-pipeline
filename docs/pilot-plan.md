# RoleTrail pilot plan

**Goal.** One applicant can find an eligible opening, review a résumé, apply on the employer’s site, and see the exact submission in RoleTrail after a restart.

**Scope.** Use the existing local app and SQLite database with one applicant, one employer board, and one Telegram destination. Keep live alerts in preview until the delivery check below.

## Execution order

| Step | Action | Pass criteria |
| --- | --- | --- |
| 1. Fix alert eligibility | Reuse the existing eligibility rules when queueing and sending personal alerts. Add a regression test for a US-only remote posting. | The US-only role stays in **All jobs** and triggers zero personal alerts. An eligible India posting triggers one simulated alert across repeated scans. |
| 2. Verify one employer feed | Run one Greenhouse board in preview from a host that can reach its public API. | Two complete checks succeed. The monitor records the last successful check, a captured role links to the employer posting, and a failed check preserves the previous snapshot. |
| 3. Verify one application | Review the résumé, submit manually on the employer’s site, and record the actual submission. | After restart, the tracker shows one submission with the exact résumé, date, channel, and follow-up. |
| 4. Verify Telegram delivery | Test repeat scans and restart with simulated delivery. Then send one owner-approved test alert. | Repeat scans and restart produce zero duplicate alerts, and the intended recipient confirms the test message arrived. |

The pilot is ready when all four checks pass. Additional boards, social intake, automated application email, hosting, and shared accounts stay outside this pilot. Revisit them when actual use identifies a need.

## Baseline evidence

- **Local workflow.** On `f8c3306`, the dashboard opened with SQLite. A disposable import added 1,298 company records and 29 historical openings. Repeating the import added zero.
- **Tests.** 263 focused Python checks passed, two skipped, and all 17 browser-assistant checks passed. The full Python run ended without a result.
- **Alert bug.** A simulated US-only posting reached the personal alert sender.
- **Network blocker.** The cloud proxy returned HTTP 403 for Greenhouse, Ashby, and Lever. None of the five starter boards was verified from that environment.

[Engineering handoff](../ENGINEERING.md) · [Resource index](../resources/README.md)
