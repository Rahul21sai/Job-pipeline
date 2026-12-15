# Startup hiring sources, 15 December 2026

The [Arsh Goyal post](https://x.com/arsh_goyal/status/2132515438156517533) supplied 20 handles. Each was matched to an employer site and a public hiring page. The live checks below found **13 additional boards**, three already connected and four public pages without a verified automated listing feed.

## Bengaluru results

Of 331 listings returned in these 16 board checks, 58 had a location containing Bangalore or Bengaluru. The [Emergent Labs board](https://job-boards.greenhouse.io/emergentlabsinc) contributed 22 of those. The other 36 came from existing boards at Sarvam AI, Composio and Smallest.ai. These are counts before deduplication, personal eligibility checks and ranking. A dash indicates that no automated board count was available.

| Handle | Company | Careers | Source | Listings | Bengaluru |
| --- | --- | --- | --- | ---: | ---: |
| @SarvamAI | [Sarvam AI](https://www.sarvam.ai/) | [Hiring page](https://www.sarvam.ai/careers) | Existing [Ashby](https://jobs.ashbyhq.com/sarvam) | 45 | 31 |
| @ParadevAI | [Paradev](https://paradev.com/) | [Hiring page](https://paradev.com/careers) | Page only | — | — |
| @MarathonFusion | [Marathon Fusion](https://www.marathonfusion.com/) | [Hiring page](https://www.marathonfusion.com/careers/) | New [Ashby](https://jobs.ashbyhq.com/Marathon%20Fusion) | 3 | 0 |
| @smallest_AI | [Smallest.ai](https://smallest.ai/) | [Hiring page](https://smallest.ai/careers) | Existing [Ashby](https://jobs.ashbyhq.com/smallest) | 2 | 1 |
| @ghostai | [Ghost](https://ghost.ai/) | [Hiring page](https://ghost.ai/careers) | New [Ashby](https://jobs.ashbyhq.com/ghost) | 4 | 0 |
| @alljoined | [Alljoined](https://www.alljoined.com/) | [Hiring page](https://jobs.ashbyhq.com/alljoined) | New [Ashby](https://jobs.ashbyhq.com/alljoined) | 6 | 0 |
| @composio | [Composio](https://composio.dev/) | [Hiring page](https://jobs.ashbyhq.com/composio) | Existing [Ashby](https://jobs.ashbyhq.com/composio) | 33 | 4 |
| @whitecircle | [WhiteCircle](https://whitecircle.com/) | [Hiring page](https://whitecircle.com/careers) | New [Ashby](https://jobs.ashbyhq.com/whitecircle) | 13 | 0 |
| @reflection_ai | [Reflection AI](https://reflection.ai/) | [Hiring page](https://reflection.ai/careers) | New [Ashby](https://jobs.ashbyhq.com/reflectionai) | 40 | 0 |
| @dodopayments | [Dodo Payments](https://dodopayments.com/) | [Hiring page](https://dodopayments.com/careers) | Page only | — | — |
| @RicursiveAI | [Ricursive Intelligence](https://www.ricursive.com/) | [Hiring page](https://www.ricursive.com/careers) | New [Ashby](https://jobs.ashbyhq.com/Ricursive%20Intelligence) | 15 | 0 |
| @Recursive_SI | [Recursive Superintelligence](https://recursive.com/) | [Hiring page](https://recursive.com/join-us) | New [Ashby](https://jobs.ashbyhq.com/recursive-superintelligence) | 8 | 0 |
| @emergentlabs | [Emergent](https://emergent.sh/) | [Hiring page](https://emergent.sh/careers) | New [Greenhouse](https://job-boards.greenhouse.io/emergentlabsinc) | 24 | 22 |
| @SpAItial_AI | [SpAItial](https://spaitial.ai/) | [Hiring page](https://spaitial.ai/careers) | New [Ashby](https://jobs.ashbyhq.com/spaitial) | 14 | 0 |
| @axiommathai | [Axiom Math](https://axiommath.ai/) | [Hiring page](https://axiommath.ai/careers/) | New [Ashby](https://jobs.ashbyhq.com/axiommath) | 3 | 0 |
| @AinaInterface | [Aina](https://www.aina.com/) | [Hiring page](https://www.aina.com/careers) | Page only | — | — |
| @AikidoSecurity | [Aikido Security](https://www.aikido.dev/) | [Hiring page](https://www.aikido.dev/company/careers) | New [Recruitee](https://aikidosecurity.recruitee.com/) | 79 | 0 |
| @nimble_search | [Nimble](https://www.nimbleway.com/) | [Hiring page](https://www.nimbleway.com/open-position) | Page only | — | — |
| @liquidai | [Liquid AI](https://www.liquid.ai/) | [Hiring page](https://www.liquid.ai/careers) | New [Ashby](https://jobs.ashbyhq.com/liquid-ai) | 23 | 0 |
| @typesafeai | [TypeSafe AI](https://typesafe.ai/) | [Hiring page](https://jobs.ashbyhq.com/typesafe-ai) | New [Ashby](https://jobs.ashbyhq.com/typesafe-ai) | 19 | 0 |

## Source checks and limitations

- Checked candidate identity using employer careers links, public board labels and listing text. The [new board register](../../data/targets/social_boards.json) contains only employers with positive adapter responses. The initial source post supplies leads, while the employer pages and board links above provide the hiring evidence.
- [Aina](https://www.aina.com/careers) showed Bangalore roles on its public careers page at review time, including software QA management. [Dodo Payments](https://dodopayments.com/careers) points to [PyjamaHR](https://jobs.pyjamahr.com/dodo-payments/risk-analyst), with Bengaluru mentioned on its careers page. The Ashby tenant named dodo could not be tied to Dodo Payments and was excluded.
- [Nimble](https://www.nimbleway.com/open-position) uses [Comeet](https://www.comeet.com/jobs/nimbleway/09.00F). [Paradev](https://paradev.com/careers) has an employer-hosted careers page. These pages can be searched after a successful page-index refresh. Unverified links stay separate from saved jobs.
- [Ricursive Intelligence](https://www.ricursive.com/careers) and [Recursive Superintelligence](https://recursive.com/join-us) are distinct employers. The Ricursive and Marathon Fusion board names contain spaces. Both returned public job URLs with encoded spaces.
- [Aikido Security](https://www.aikido.dev/company/careers) links to its [Recruitee page](https://aikidosecurity.recruitee.com/). Its [public XML](https://aikidosecurity.recruitee.com/api/offers.xml) encloses offers in a single wrapper. The parser now accepts that documented capture shape while rejecting ambiguous and error responses.

Counts reflect the direct probes. Scheduled collection results may change as employers update their openings.
