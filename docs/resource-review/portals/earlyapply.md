# EarlyApply

**Connect the public snapshot.** On 15 December 2026, [EarlyApply](https://earlyapply.site/) referenced a [static JSON feed](https://jobradar83082780.blob.core.windows.net/$web/jobs.json). One anonymous read returned 8,714 rows. RoleTrail's location rules found 841 India records, of which 756 had been observed by the publisher within 24 hours. These are candidate records before destination checks and duplicate removal.

The public page advertises a 15-minute collection cycle. RoleTrail checks the [page policy](https://earlyapply.site/robots.txt) and verifies that the page still names the reviewed asset. There is no dependency on an authenticated API. The connector rejects snapshots older than a day, drops unsupported links and portfolio labels, and retains specific posting URLs on recognized employer or ATS domains. It never follows those links during collection.

**Product lesson.** Separate first sighting, latest sighting and publication date. Estimated dates stay blank. A fresh observation can be an older vacancy. Direct employer records take precedence when both sources identify the same posting.
