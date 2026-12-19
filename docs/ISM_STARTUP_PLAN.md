# ChipSutra — startup plan for the India Semiconductor Mission (Semicon 2.0)

**Audience:** founder, CA, company secretary, prospective investors.
**As of:** 19 December 2026, one day after the Semicon 2.0 **Pillar 1 (Design)** guidelines went live.
**Companion doc:** [INDIA_SEMICONDUCTOR_FUNDING.md](./INDIA_SEMICONDUCTOR_FUNDING.md) holds the scheme detail,
contacts and email templates. This doc is the operating plan: what to build, register, sell and file, in order.

> This is planning material, not legal or tax advice. Every eligibility question marked **Confirm** must be
> answered in writing by ISM / C-DAC or signed off by the CA before money is committed.

---

## 1. What changed this week

On **18 Dec 2026** MeitY launched the Pillar 1 (Design) guidelines (dated 15 Dec) and opened applications for
Pillars 1–4 on the ISM portal ([PIB 2351746](https://www.pib.gov.in/PressReleasePage.aspx?PRID=2351746),
[PIB 2351749](https://www.pib.gov.in/PressReleasePage.aspx?PRID=2351749),
[portal.ism.gov.in](https://portal.ism.gov.in/submit-application)). The application window is three years.

| Pillar 1 category | Support | Who is eligible |
|---|---|---|
| **Cat 1** Strategic IPs / chips / SoCs | C-DAC RfP, competitive bid; IP co-owned with C-DAC | Indian-HQ company **owned and controlled by Indian citizens** |
| **Cat 2** Commercial IPs / chips / SoCs | **Design Infrastructure Support** (EDA grid, MPW, IP cores, post-silicon validation). **P-DLI seed**: milestone-linked *advance* of 50% of project cost or ₹15 Cr, whichever is lower (startups/MSMEs). **Equity co-investment** beyond ₹15 Cr alongside VC/PE | Indian-HQ company owned and controlled by Indian citizens **or OCIs** |
| **Cat 3** Deployment-linked incentive | **9% of net sales** for 5 years; ₹30 Cr per application, ₹120 Cr per company | Cat 1/2-eligible applicants; product **first launched after 31 Aug 2026 with no prior sales** |

Source: [Semicon 2.0 gazette, 31 Aug 2026](https://portal.ism.gov.in/documents/Gazette_Notification_Semicon_2.0.pdf), §3.1–3.3.
Pillar 5 (R&D) and Pillar 6 (Talent) guidelines are listed on the portal as "updating soon".

**Cross-checked on ISM's own site** ([ism.gov.in/schemes/semicon2.0](https://www.ism.gov.in/schemes/semicon2.0/),
last updated 18 Dec 2026; homepage banner: "Applications are invited under Pillar 1, 2, 3 & 4"). It confirms the
table above and adds these details:

- **Fee:** ₹10,000 + GST per Pillar 1 application. For Cat 2 and Cat 3 the registration fee is the same ₹10,000
  and is adjusted against the first application. The page lists no separate registration fee for Cat 1. Application steps are
  Registration → Proposal with a Detailed Project Report → Fee → Appraisal, with support released over six years.
- **Design Infrastructure Support (Cat 2):** the EDA-tools grid and multi-project wafer access go to Indian
  academic institutions and *eligible startups and MSMEs*; IP cores, Compute Sub-System and post-silicon
  validation go to *all* eligible applicants.
- **Companies that are not startups or MSMEs** get **royalty financing** (5% of net revenue until 1.5× the support
  is recovered) or equity co-investment instead of seed.
- **Exit terms:** seed or equity route, the higher of seed plus market value of government equity, or 1.5× total
  support. Royalty route, 1.5× if you exit within four years of the last disbursement, 2× after that.
- **Cat 3** is open only to applicants already eligible under Cat 1 or Cat 2, so the Cat 2 application comes first.
- **Cat 2 conditions:** IP rights and all associated design and development files stay in India; the applicant
  may also use the separate Research, Development and Innovation (RDI) Scheme.
- **Pillars 5 and 6:** fee "will be notified soon"; separate guidelines to follow. Pillar 6 applicants are Indian
  academic institutions, R&D organisations, scientific societies and training institutions, not companies.
- **Help desk:** helpdesk@ism.gov.in.

The guideline PDFs are hosted on a CDN that blocked scripted downloads, so the full Pillar 1 guidelines were
**not** read for this update. Download them in a browser from the
[ISM guidelines page](https://www.ism.gov.in/notifications/guidelines/semicon2) and have the CA read eligible
costs and milestone rules.

Three changes from the old DLI matter most for ChipSutra:

1. **Advance, not reimbursement.** Seed money is released against milestones up front, so a small team can
   actually start the project.
2. **Equity co-investment.** The government invests alongside a VC/PE round on the same terms, so raising a
   private round now *unlocks* scheme money rather than competing with it.
3. **Seed has an exit price.** Leaving the seed/equity route costs the higher of (seed + market value of the
   government's equity) or **1.5× the support** (gazette §3.2.5(ii)). Model this before accepting.

---

## 2. The honest fit: ChipSutra is not "semiconductor IP" today

Every Pillar 1 category funds **semiconductor IPs, chips and SoCs**. The gazette does not mention EDA or
verification *software*, and EDA tools appear only as infrastructure **given to** applicants (the ChipIN EDA
grid), not as a fundable product.

So an application that says "fund our AI testbench generator" is likely to be read as software and
rejected. The plan therefore runs three tracks in parallel:

| Track | What it is | Scheme route | Realistic timing |
|---|---|---|---|
| **A. Software company** | ChipSutra Community (open source) + ChipSutra Enterprise (paid, on-prem) sold to chip-design teams | None directly; revenue, VC, incubator grants | Now |
| **B. Verified-IP product line** | A new, separately branded line of **Indian-owned, pre-verified IP cores and verification IP**, built and proven with ChipSutra's own flow | **Cat 2 seed** for the IP project, then **Cat 3** on its sales | Apply after Track A has a team, a cost ledger and an ISM answer in writing |
| **C. Talent partner** | ChipSutra lab image inside colleges on ChipIN EDA | **Pillar 6** with an institution as applicant; ChipSutra as technology partner | When Talent guidelines publish |

Track B is the only path to direct Pillar 1 money, and it rests on one open question:

> **Confirm (write to ISM before drafting a DPR):** Does a commercial **verification IP** (protocol monitors,
> SVA property sets and reference models delivered as licensable IP), or a set of **pre-verified peripheral
> IP cores**, qualify as "semiconductor IP" under Category 2? And does a free open-source release before
> 31 Aug 2026 count as a prior "launch" for Category 3?

The second half matters: ChipSutra Community has been public since July 2026. To stay safely inside
Category 3, the scheme-facing product must be a **distinct commercial product, first sold after the
application is acknowledged**. Do not sell, invoice or "beta-license" anything you intend to claim under
Category 3 before that.

---

## 3. Company setup (blocks everything — weeks 1–4)

None of the schemes pay an individual or a GitHub repository.

| # | Item | Why | Owner |
|---|---|---|---|
| 1 | **Private Limited company**, headquartered in India, with operational staff in India | Gazette §3.2.3 eligibility | CS |
| 2 | Cap table that keeps **control with Indian citizens** (OCIs also allowed for Cat 2, not Cat 1) | Eligibility; also check before every funding round | CS + counsel |
| 3 | **DPIIT Startup India** recognition | Seed route is for eligible startups/MSMEs | Founder |
| 4 | **Udyam** MSME registration | Same; also state-policy benefits | Founder |
| 5 | GST, current account, PAN/TAN in the company name | Disbursement and invoicing | CA |
| 6 | **IP assignment deed**: code, models, golden DUTs, brand from Sri Harsha Duppalli to the company | Scheme-funded IP must belong to the applicant and stay in India | Counsel |
| 7 | **Trademark filing** for "ChipSutra" (move ™ to ®) | Brand protection before marketing spend | Counsel |
| 8 | **Provisional patents** on the claim-label / mutation-proof flow and scaffold-fill generation | Appraisal optics; IPR filing is typically an eligible cost | Counsel |
| 9 | CA-maintained **cost ledger** by head (manpower, compute, tools, IPR) from day 1 | Spend is counted only from application acknowledgement; heads must be auditable | CA |

---

## 4. Product and repository plan

### 4.1 Open-core split

| | Community (this repo) | Enterprise (new private repo) |
|---|---|---|
| Licence | MIT + attribution | Commercial EULA |
| Contents | Generation modules, Verilator loop, claim labels, evidence record, ChipSutra-VLSI | SSO (SAML/OIDC), vendor-simulator adapters (Questa/VCS/Xcelium), audit export, air-gapped installer, admin console, support tooling |
| Hosting | GitHub, public | Private, with scheme-funded design files on **India-resident infrastructure** |
| Contributions | Contributors agree to the repo licence; add a CLA before accepting large external PRs, so the company can dual-license | Employees and contractors under IP-assignment agreements |

**Confirm:** if a Track B project is funded, the gazette requires "IP rights and all associated design and
development files" to remain within India (§3.2.4). Verify where your code host stores data; if it cannot
guarantee India residency, host the funded IP's repositories on India-region infrastructure you control.

### 4.2 Production readiness (status)

| Item | Status |
|---|---|
| Branch protection on `main`, required CI checks, secret scanning + push protection | Done (19 Dec 2026) |
| CODEOWNERS, PR/issue templates, CONTRIBUTING, SECURITY, CHANGELOG | In review |
| Auth hardening, hash-chained audit log, compute guard, non-root container, rule packs | In review |
| First tagged release (`v1.0.0`) with release notes | After the open PRs merge |
| `server.py` router split, structured logging, backup/restore drill, SSO | Next — see [REPO_PLAN.md](./REPO_PLAN.md) |

### 4.3 Proof that appraisers and customers will check

1. **Live demo** on chipsutra.org: counter → Generate → Verilator PASS → mutant killed → evidence record.
2. **Published eval numbers** from `scripts/prove_designs.py` (21 golden DUTs) with a reproducible command.
3. **Two pilot letters** (design startup or college) stating what was used and what it saved.
4. **A first paying customer**, even small. Revenue is the strongest signal for both VCs and the
   "offtake" parameter ISM evaluates (gazette §7.1).

---

## 5. Go-to-market

### 5.1 Who to sell to first

| Segment | Why they buy | Approach |
|---|---|---|
| **Scheme-funded chip startups** (PIB: 24 DLI-supported startups; 105 startups on C2S EDA) | Small DV teams, deadlines tied to milestones, on ChipIN vendor EDA already | Direct outreach; position as "DV copilot on top of your ChipIN licences" |
| **Design-services companies** (Bangalore, Hyderabad, Noida) | Billable-hour pressure on testbench and SVA boilerplate | Paid pilot per project |
| **Academic labs** (PIB: 400 institutions on C2S) | Teaching DV without per-seat licences | Free Community + paid lab support; feeds Track C |
| **Captive design centres / GCCs** | Large DV org, strict data rules | Later — needs SSO, audit, on-prem (Enterprise) |

### 5.2 Pricing hypothesis (to test, not to publish yet)

| Tier | Contents | Hypothesis |
|---|---|---|
| Community | Open source, self-hosted | Free |
| Team | Hosted or on-prem, email support | Annual per-team subscription |
| Enterprise | SSO, audit, vendor-sim adapters, SLA, air-gapped | Annual site licence |
| Verified IP (Track B) | Per-core licence + per-unit royalty | Standard IP licensing |

Validate price with the first three paying customers before writing it into any DPR.

---

## 6. Funding stack, in order

| Stage | Source | Use | Condition |
|---|---|---|---|
| 0 | Founder + revenue from pilots | Company setup, IP filings, demo | — |
| 1 | **Incubator / MeitY TIDE 2.0 / state ESDM schemes** (Karnataka, Telangana, UP, Gujarat) | First hires, compute | Incubator admission; state policy terms |
| 1 | **ChipIN EDA access** (Design Infrastructure Support) | Licensed vendor EDA for Track B development and vendor-sim adapter testing | DPIIT/MSME status; apply via the ISM portal |
| 2 | **Seed VC round** | Team of 5–8, Enterprise edition | Keep Indian control in the term sheet |
| 3 | **Cat 2 P-DLI seed** for the Track B IP project | 50% of approved IP project cost, up to ₹15 Cr, as milestone advances | Written ISM confirmation that the product is semiconductor IP; matching 50% funded privately |
| 3 | **Equity co-investment** | Scale beyond ₹15 Cr | Must have raised from VC/PE first |
| 4 | **Cat 3 DLI** | 9% of Track B net sales for 5 years | Product first launched after the scheme, no earlier sales |
| — | **Pillar 6 Talent** (institution as applicant) | Lab rollout | Talent guidelines not yet published |

**Illustrative Cat 2 project shape (not a quote):** a 24-month verified-IP project with a ₹4 Cr total cost
would draw up to ₹2 Cr of seed in milestone tranches, with ₹2 Cr matched from the company. Manpower,
compute and IPR should be costed under the published heads once the Design guidelines are read in full.

---

## 7. Team

| Role | When | Why |
|---|---|---|
| Founder / CEO, product and DV architecture | Now | — |
| **Senior DV engineer** (UVM/SVA, 8+ years) | First hire | Credibility with customers and appraisers; owns golden models and Track B IP |
| ML / backend engineer | Second | Model, eval suite, scale |
| BD lead with Indian semiconductor network | After first pilots | Startup and design-services sales |
| CA and company secretary (retainer) | Now | Scheme compliance is continuous, not a one-off filing |
| Advisors: a fabless founder and an academic DV professor | Now | DPR review, pilot introductions, Talent-track partner |

---

## 8. Twelve-month milestones

| Window | Company | Product | Scheme / market |
|---|---|---|---|
| **Days 0–30** | Pvt Ltd, DPIIT, Udyam, GST, IP assignment, trademark filed | Merge open PRs; tag `v1.0.0`; live demo stable | Register on the ISM portal; **send the §2 eligibility question to ISM / C-DAC in writing**; download and read the 34-page Design guidelines |
| **Days 31–90** | CA cost ledger live; provisional patents | Enterprise repo scaffold; SSO + audit export | 3 pilots (2 startups, 1 college); apply for ChipIN EDA access; incubator / TIDE application |
| **Days 91–180** | Seed round closes with Indian control | Enterprise v1 to first paying customer; Track B scoped (first 3 IP cores) | If ISM confirms fit: file Cat 2 for Track B. Otherwise: run Track A on revenue + VC only |
| **Days 181–365** | Team of 5–8, led by the senior DV hire | Track B first core delivered with evidence pack | Track B launched commercially **after** acknowledgement, so it qualifies for Cat 3; Talent track application with a partner institution once guidelines publish |

---

## 9. Risks

| Risk | Impact | Mitigation |
|---|---|---|
| ISM says AI verification software is not semiconductor IP | No Pillar 1 money for Track A | That is why Track A is planned to stand on revenue and VC; Track B exists for scheme fit |
| A pre-scheme public release disqualifies a Cat 3 product | Lose the 9% sales incentive | Keep Track B a distinct product, first sold after acknowledgement |
| Foreign investor tips control away from Indian citizens | Ineligible for Cat 1/2 | Counsel reviews every term sheet against §3.1.3 / §3.2.3 |
| Seed exit cost (≥ 1.5× support) | Expensive if acquired early | Model the exit before signing; prefer royalty or equity terms that fit the cap table |
| Spending before acknowledgement | Not eligible | CA approves every scheme-related spend date |
| Over-claiming in a DPR (UVM sign-off, "any design") | Rejection by technical reviewers | Same honesty rules as the product: claim labels, no invented VIP, engineer-in-the-loop |
| Solo-founder bus factor | Appraisers score implementation capacity (gazette §7.1) | First senior DV hire is the top priority after incorporation |

---

## 10. This week

1. Register the company on [portal.ism.gov.in](https://portal.ism.gov.in/submit-application) (registration only; do not submit).
2. Download the **Pillar 1 Design guidelines (15 Dec 2026)** and have the CA read eligible-cost heads and milestone rules.
3. Email ISM (helpdesk@ism.gov.in) and C-DAC the §2 eligibility question, using the templates in
   [INDIA_SEMICONDUCTOR_FUNDING.md §7](./INDIA_SEMICONDUCTOR_FUNDING.md#7-email-templates-short).
4. Start incorporation and the IP assignment deed.
5. Merge the open repository PRs and tag the first release, so the public repo looks like what it is: a
   maintained product.

---

## Sources

| Document | Link |
|---|---|
| Semicon 2.0 gazette (31 Aug 2026) | https://portal.ism.gov.in/documents/Gazette_Notification_Semicon_2.0.pdf |
| Pillar 1 launch, applications live (PIB, 18 Dec 2026) | https://www.pib.gov.in/PressReleasePage.aspx?PRID=2351746 |
| Design pillar provisions (PIB, 19 Dec 2026) | https://www.pib.gov.in/PressReleasePage.aspx?PRID=2351749 |
| ISM application portal | https://portal.ism.gov.in/submit-application |
| ISM Semicon 2.0 scheme page (pillars, categories, fees; last updated 18 Dec 2026) | https://www.ism.gov.in/schemes/semicon2.0/ |
| ISM Semicon 2.0 guidelines and gazette downloads | https://www.ism.gov.in/notifications/guidelines/semicon2 , https://www.ism.gov.in/notifications/gazette-notification/semicon2 |
| ISM help desk | helpdesk@ism.gov.in |
| Guidelines for Pillars 2–4 (16 Sep 2026) — for format only; ChipSutra does not apply there | https://portal.ism.gov.in/documents/Guideline-document_Semicon_2.0.pdf |
