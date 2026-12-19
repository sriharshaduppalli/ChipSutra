# ChipSutra — India semiconductor schemes: where money and access actually come from

**Audience:** founders / CA / counsel. Not a grant application.  
**As of:** 26 September 2026, with a status update on **19 December 2026**: Semicon 2.0 Pillar 1 (Design) guidelines are published and applications are live (see §3.3). Operating plan: [ISM_STARTUP_PLAN.md](./ISM_STARTUP_PLAN.md). Re-read live guidelines before paying any fee or filing a DPR.  
**Product fact:** ChipSutra is an **AI verification copilot and Indian design-IP stack** (ChipSutra-VLSI + protocol packs + OSS DV loop). It is **not** a fab, OSAT, SPECS component factory, or a replacement for licensed Questa/VCS/Jasper.

**The honest filter:** most ISM money is for **chips, IP cores, and manufacturing**. ChipSutra gets cash only if MeitY / ISM / C-DAC accept the product as **semiconductor design IP or semiconductor-linked design**. Until that is confirmed in writing, treat **ChipIN / C2S (access + talent)** as the path you can execute now, and **P-DLI / Semicon 2.0 Design** as a prepared application, not a cheque.

---

## 1. What to do this month vs what to wait for

| Priority | Action | Cash? | Can you start today? |
|----------|--------|-------|----------------------|
| 1 | Incorporate / confirm **Indian Pvt Ltd**, **>50% resident-Indian beneficial ownership**, DPIIT Startup, Udyam MSME | No | Yes — this blocks every fiscal scheme |
| 2 | **ChipIN EDA grid** (startup/MSME via DLI portal if still accepting; academia via C2S) | Access, not cash | Ask C-DAC this week |
| 3 | **C2S college pilots** (ChipSutra lab image on top of ChipIN tools) | Letters of use, later co-applicant for talent/R&D | Yes |
| 4 | **Patents / copyright** on ChipSutra-VLSI, TB architecture engine, auto-formal pack | Eligible spend later | File provisionals |
| 5 | **Semicon 2.0 Design (Pillar 1)** — wait for **category guidelines + ISM application portal** | Possible seed / fiscal | **No filing until guidelines exist** |
| 6 | Legacy **DLI P-DLI / Deployment** | Possible reimbursement | Only if C-DAC confirms the **application window is still open** |
| 7 | **Talent / R&D (Semicon 2.0 C9–C10)** | Up to 75% of project cost (reported) | University / C-DAC **co-applicant**, not ChipSutra alone |
| 8 | Fabs, ATMP, SPECS, machines & materials | No | Do not apply |

**Do not start the public API VM or invent silicon claims to look more “chip-like.”** A live, honest Community demo (Pure SV TB → Verilator PASS → architecture + auto-formal) is stronger than a fake SoC story.

---

## 2. Legal and company gaps (fix these before any fiscal claim)

Schemes pay **a company in India**, not a GitHub repo.

DLI guidelines define the applicant as a **Private Limited or Public Limited company** and require **domestic status**: more than 50% capital beneficially owned by resident Indian citizens and/or Indian companies ultimately owned and controlled by resident Indians, **retained for three years after claiming incentives**. Startups are as per **DPIIT** norms; MSMEs as per **Udyam**. Application is **₹10,000** non-refundable on the DLI portal. Eligible spend is counted **only after acknowledgement** of the application (invoices dated earlier do not count).

Sources: [DLI FAQ](https://www.chips-dli.gov.in/DLI/Faq), [DLI Guidelines (MeitY, 30 Dec 2022 PDF)](https://www.meity.gov.in/static/uploads/2024/02/Guidelines-for-Design-Linked-Incentive-DLI-Scheme-30.12.2022.pdf).

### Checklist

| Item | Why schemes care | ChipSutra status to verify internally |
|------|------------------|--------------------------------------|
| Indian **Pvt Ltd** with CIN | Applicant must be a company | Confirm CIN, registered office, directors |
| **>50% resident-Indian** beneficial ownership | Domestic-company test | Cap table + shareholder register |
| **DPIIT** startup recognition | Startup definition for P-DLI / infrastructure | [startupindia.gov.in](https://www.startupindia.gov.in/) |
| **Udyam** MSME | MSME definition | [udyamregistration.gov.in](https://udyamregistration.gov.in/) |
| **GST + current account** in company name | Disbursement via PFMS / bank transfer | |
| **IP assignment** (code, models, goldens) to the company | IPR clause if domestic status later changes | GitHub org vs personal accounts |
| **No foreign-control** that would fail the 50% test after a US/SG round | Keep Indian control if you will claim | Structure SAFEs/CCPS carefully |
| **CA + company secretary** on retainer | DPR, eligible spend, QRRs | Do not draft fiscal claims without them |

If any row is missing, **do not pay the DLI fee yet**. Fix the entity first.

---

## 3. Scheme map (official sources)

### 3.1 ChipIN Centre + C2S — access you can pursue now

**What it is:** MeitY ChipIN Centre at **C-DAC Bangalore**: centralised **Synopsys / Cadence / Siemens** (and other) EDA, MPW, packaging coordination, IP-core repository, training. C2S (Chips to Startup) is the academic/R&D programme on the same grid.

**What ChipSutra gets:** not a grant. **Licensed vendor EDA** for a qualifying Indian startup/MSME or for a partner college. That is the stack ChipSutra should sit **on top of** (AI DV copilot), not replace.

**How to ask:**

| Who | How |
|-----|-----|
| **Startups / MSMEs** | DLI portal: [chips-dli.gov.in](https://www.chips-dli.gov.in/DLI/HomePage) → apply / EDA. C2S page states domestic startups/MSMEs apply there: [c2s.gov.in request steps](https://c2s.gov.in/request_for_EDA_Tool.jsp) |
| **Academic / R&D (not already on C2S)** | Head of institution emails **chipin@cdac.in** and **support.c2s@meity.gov.in** with required tools. Then ChipIN Support Centre + EULA + WAN IP whitelist. Steps: [c2s.gov.in/request_for_EDA_Tool.jsp](https://c2s.gov.in/request_for_EDA_Tool.jsp) |
| **C2S programme site** | [https://c2s.gov.in/](https://c2s.gov.in/) · ChipIN overview: [c2s.gov.in/chipin.jsp](https://c2s.gov.in/chipin.jsp) · Tool list: [c2s.gov.in/EDA_Tool.jsp](https://c2s.gov.in/EDA_Tool.jsp) |
| **ChipIN ops (reported)** | Support centre `https://chipin.cdacb.in/` · Cloud `https://chipin-cloud.cdacb.in` (credentials issued by ChipIN after approval) |

**ChipSutra improvement needed:** a **C2S lab image** (Docker + `chipsutra-vlsi:3b`) that a CI can run: `counter_en` → Generate TB → Verilator PASS → Architecture/review → auto-formal. Two college **letters of use** beat a ₹15 Cr DPR that has never been in a lab.

---

### 3.2 Legacy DLI (C-DAC nodal) — cash + EDA, **window may be closed**

**Notified:** Gazette **CG-DL-E-21122021-232049**, 21 December 2021.  
**Guidelines:** MeitY R&D-E, **30 December 2022** (file EE-9/5/2021-R&D-E).  
**Nodal:** C-DAC. **Portal:** [https://chips-dli.gov.in/DLI/applyforDLI](https://chips-dli.gov.in/DLI/applyforDLI)

**Application window in the guidelines:** initially **three years from 01-01-2022** (i.e. through **31-12-2024** unless MeitY extended it). The public homepage still quotes that window. **Email C-DAC before paying ₹10,000** and ask whether new P-DLI / EDA applications are accepted, or whether you must wait for Semicon 2.0.

| Instrument | Official terms (guidelines / FAQ) | Fit for ChipSutra |
|------------|-----------------------------------|-------------------|
| **Design infrastructure (EDA / IP repo / MPW)** | Startups & MSMEs. MPW + post-silicon reimbursement **up to ₹30 lakh** per application. EDA grid + IP repository access. | **Strong for EDA access.** MPW cash is for **fabricating a chip**, not for shipping a copilot. |
| **Product DLI (P-DLI)** | Startup/MSME. Reimburse **up to 50% of eligible expenditure**, ceiling **₹15 crore / application**. Design must be demonstrable in an **operational environment** and **ready for volume production**. Spend **after acknowledgement**. Manpower ≤ **50%** of approved incentive. | **Uncertain.** Works if the “product” is **Indian verification IP** (weights + protocol packs + SVA bind) used in a real DV flow — not “we generate UVM for any SoC.” Volume production = **licensed product in use**, not GitHub stars. |
| **Deployment DLI** | Domestic company / startup / MSME. **6%→4% of net sales** over 5 years, ceiling **₹30 crore / application**. Net-sales threshold **₹1 crore/year** (startup/MSME) or **₹5 crore/year** (other domestic). | **Not now.** ChipSutra does not have that semiconductor-design sales run-rate. Revisit after paid Indian design-house customers. |

**Eligible expenditure (what a CA can book if you are approved):** manpower (scientific/technical), specialised R&D capex (servers/workstations), **EDA/CAD and verification tools not already given by the nodal agency**, IPR filing, field trials / silicon bring-up, MPW / NRE / masks.

**Implication:** if ChipSutra is **not** the DLI applicant, **DLI-approved fabless companies** may still book **ChipSutra licences** as eligible “verification tools” spend. That is a **customer GTM** motion (sell to the 24 sanctioned DLI chip projects / 95 EDA-access companies cited in PIB), not ChipSutra receiving P-DLI itself.

**Contacts (official pages):**

| Person / office | Role | Contact |
|-----------------|------|---------|
| C-DAC DLI PMU, Noida | Nodal implementation | `pmudli@cdac.in`, `support.chips-dli@cdac.in` · C-56/1, Sector-62, Noida 201307 · +91-120-2210800 ext 721 |
| Mr. Abhishek Tiwari, Scientist-F / JD, C-DAC Noida | DLI ops | +91-8920175458, +91-120-2210890 |
| Mr. Nishit Gupta, Scientist-E, MeitY | MeitY DLI | Electronics Niketan, CGO Complex, Lodhi Road, New Delhi 110003 · +91-9560924355, +91-11-24301249 |
| Support emails | Same | `support.chips-dli@cdac.in`, `pmudli@cdac.in` |

PIB context (do not treat as your eligibility): [DLI / ChipIN usage note, Jan 2026](https://www.pib.gov.in/PressReleasePage.aspx?PRID=2211220) — 24 chip-design projects sanctioned; ~95 companies on industry-grade EDA; ChipIN described as a large centralised user base.

---

### 3.3 Semicon 2.0 / ISM 2.0 — the live fiscal umbrella

> **Update, 19 Dec 2026.** Pillar 1 (Design) guidelines (dated 15 Dec) were launched on **18 Dec 2026** and
> applications for Pillars 1–4 are **live** on [portal.ism.gov.in](https://portal.ism.gov.in/submit-application)
> ([PIB 2351746](https://www.pib.gov.in/PressReleasePage.aspx?PRID=2351746)). Confirmed terms from the gazette:
> Cat 2 seed = milestone-linked **advance** of 50% of project cost or ₹15 Cr (lower), plus equity co-investment
> alongside VC/PE; Cat 3 DLI = **9% of net sales** for 5 years, ₹30 Cr per application / ₹120 Cr per company,
> for products first launched after 31 Aug 2026. Pillar 5 (R&D) and Pillar 6 (Talent) guidelines are still
> "updating soon". The ₹15 Cr figure below is now gazetted, but it is still a **ceiling, not an approval**,
> and ChipSutra's fit as "semiconductor IP" must be confirmed in writing — see
> [ISM_STARTUP_PLAN.md §2](./ISM_STARTUP_PLAN.md#2-the-honest-fit-chipsutra-is-not-semiconductor-ip-today).

**What was notified:** MeitY **Semicon 2.0** — Scheme for Development of Semiconductor Design and Manufacturing Ecosystem in India, **31 August 2026**. Six pillars, ten categories. Application window **initially three years**. Project duration **up to six years**. **ISM is the nodal agency**; design/deployment may be implemented **with C-DAC**. Category-wise **detailed guidelines** (and C-DAC RFPs for strategic design, plus separate R&D/talent guidelines) were described as **to be issued separately**.

Sources:

- PIB 31 Aug 2026: [PRID 2304963](https://www.pib.gov.in/PressReleasePage.aspx?PRID=2304963)
- ISM: [https://www.ism.gov.in/](https://www.ism.gov.in/)
- Gazette / MeitY file cited in secondary summaries: **F. No. W-38/6/2025-IPHW**, 31 Aug 2026 (obtain the **English gazette PDF** from [egazette.gov.in](https://egazette.gov.in/) or MeitY before drafting a DPR)
- Budget 2026–27 ISM 2.0 note: [PIB PDF](https://static.pib.gov.in/WriteReadData/specificdocs/documents/2026/feb/doc202627782101.pdf) — ₹1,000 crore FY provision for ISM 2.0; DLI line in the modified programme also cited at ₹1,000 crore with up to ₹15 crore per company (budget language, not your approval)

**Pillar 1 Design (the only cash pillar ChipSutra should even discuss):**

| Category (PIB wording) | How to position ChipSutra | Status |
|------------------------|---------------------------|--------|
| Semiconductor **IPs**, chips, SoCs, modules for **national / strategic** priorities | ChipSutra-VLSI + auto-formal + protocol packs as **verification IP** for strategic SoC programmes (C-DAC RFP when issued) | Wait for **C-DAC RFP** |
| Same for the **commercial** sector | Product DLI-style seed: press/KPMG reported **milestone advance up to ₹15 crore or 50% of project cost** (whichever is lower), plus possible **equity co-invest** or **royalty** (5% of net revenue until 1.5× recovery) | **Unconfirmed until category guidelines.** Do not quote ₹15 Cr to investors as “approved.” |
| **Deployment-linked** incentive for IPs/chips/SoCs | Sales-linked; later | Need Indian design-IP invoices |

**Pillars ChipSutra must not apply under:** machines & materials; silicon / compound / display fabs; ATMP/OSAT. Those have ₹500 Cr–₹20,000 Cr investment floors. ChipSutra’s role is **vendor to those design teams**.

**R&D (C9) and Talent (C10):** public summaries of the gazette describe **up to 75% of project cost** (including state incentive) for R&D organisations and training institutions. ChipSutra should be the **technology partner**; the **eligible applicant** is typically a university, C-DAC, NIELIT, or Section-8 / research body.

**Approval routing (public summaries):** design/talent projects — Secretary MeitY (< ₹100 Cr), Minister (₹100–500 Cr), Cabinet (> ₹500 Cr). ChipSutra-scale proposals should stay **under ₹100 Cr** and expect Secretary-level if they qualify at all.

**Action:** watch [ism.gov.in](https://www.ism.gov.in/) weekly. When the **application portal and category PDFs** appear, have the CA map ChipSutra-VLSI to **“Semiconductor IP”** using: model cards, eval suite, patents, C2S letters, two paying Indian DV customers.

---

### 3.4 SPECS and manufacturing incentives — skip

**SPECS** (Scheme for Promotion of Manufacturing of Electronic Components and Semiconductors) is a **manufacturing** incentive. ChipSutra does not ship components. Do not file.

ISM 1.0 manufacturing frame (₹76,000 crore, up to 50% fiscal on fabs/ATMP, 10 projects ~₹1.60 lakh crore as of Dec 2025) is similarly **not** a software grant. Source: [ISM 2.0 budget brief](https://static.pib.gov.in/WriteReadData/specificdocs/documents/2026/feb/doc202627782101.pdf).

---

### 3.5 Adjacent India money (not ISM, still real)

Use these while Semicon 2.0 guidelines are incomplete.

| Programme | What it is | URL / start |
|-----------|------------|-------------|
| **DPIIT Startup India** | Recognition (required by DLI startup definition); tax/compliance benefits | [startupindia.gov.in](https://www.startupindia.gov.in/) |
| **Startup India Fund of Funds 2.0** | Gazette 13 Apr 2026, ₹10,000 Cr corpus via AIFs — **indirect VC**, not a MeitY chip grant | [egazette.gov.in 271764](https://egazette.gov.in/WriteReadData/2026/271764.pdf) |
| **SIDBI / Fund of Funds 1.0** | Same idea, earlier vintage | [sidbi.in](https://www.sidbi.in/) |
| **MeitY TIDE 2.0 / GENESIS / incubators** | Grants through MeitY-recognised incubators (often ₹7–50 lakh stages) | [meity.gov.in](https://www.meity.gov.in/) — search TIDE 2.0; talk to a semiconductor incubator C-DAC already uses |
| **State ESDM / semiconductor policies** | Karnataka, Telangana, Gujarat, UP often add capex/opex or talent subsidies **on top of** central schemes | State IT/ESDM department sites |
| **NIDHI / DST** | Only if a research partner leads | [nstedb.com](https://www.nstedb.com/) |

---

## 4. How to frame ChipSutra so a scheme officer does not reject it as “just SaaS”

**Weak DPR:** “AI chatbot that writes UVM for any chip in the world.”  
**Fundable DPR:** “Indian **verification IP** and **semiconductor-linked design software**: local LLM weights (ChipSutra-VLSI), protocol packs (APB/AXI-Lite/SPI/…), SVA auto-formal bind, evidence packs for Community DV. Deployed on-prem so RTL never leaves India. Complements ChipIN vendor EDA; does not replace it.”

Map product → scheme language:

| ChipSutra artifact | Scheme phrase to use | Phrase to avoid |
|--------------------|----------------------|-----------------|
| `chipsutra-vlsi` GGUF / LoRA | Semiconductor **design IP** (verification) | “ChatGPT for chips” |
| Protocol goldens + SVA packs | **IP cores** for DV | “We generate VIP for PCIe/CHI” |
| Auto-formal + bind | Formal **property IP** | “Jasper replacement” |
| Evidence ZIP / manifests | Reproducible design assurance | “Sign-off certificate” |
| C2S Docker lab | Talent / C2S complement | “National EDA grid replacement” |

Keep the Community honesty rules in the DPR appendix: UVM needs vendor sim; no invented CSR/VIP; engineer-in-the-loop. Scheme officers who know DV will reject over-claims.

---

## 5. What else to improve before any fiscal application

These are **eligibility and appraisal** items, not random product wishes.

| Gap | Why it blocks funding | Minimum bar |
|-----|----------------------|-------------|
| **Public site still Emergent-era** | Appraisal includes “operational environment.” A broken chipsutra.org fails that test. | Live `https://chipsutra.org` + `https://api.chipsutra.org/api/health` on the current repo (see [CHIPSUTRA_ORG_LAUNCH.md](./CHIPSUTRA_ORG_LAUNCH.md)). Fix billing/Atlas **before** starting the VM. |
| **No Indian paying DV customer** | Deployment DLI needs net sales; P-DLI needs volume-ready operational use. | 1–2 **Indian** design houses or C2S labs on a paid/MoU Community or support contract. |
| **IP not in the company** | Guidelines allow nodal agency to secure IPR if domestic status is lost. | Assignment deeds: models, goldens, `backend/` engines → Pvt Ltd. |
| **No patents / copyright filings** | Explicit eligible spend; also appraisal optics. | Provisionals on auto-formal-from-RTL, TB architecture parse, ChipSutra-VLSI training recipe. |
| **DPR looks like a global EDA clone** | Officers compare you to ChipIN Synopsys hours. | Position as **AI DV layer + Indian weights**, with a ChipIN partnership letter if possible. |
| **No C2S evidence** | Talent pillar needs an institution. | 2 colleges from [C2S EDA-supported list](https://c2s.gov.in/EDA_Tool_Support.jsp) with a 4-week lab report. |
| **Cap table / foreign control** | 50% Indian beneficial ownership, 3-year lock after claims. | Term sheets that preserve Indian control. |
| **Eligible spend started too early** | DLI: spend **before acknowledgement does not count**. | Do not “pre-spend” GPU/servers expecting reimbursement. |
| **UVM / VIP over-claim** | Technical appraisal will include VLSI reviewers. | Stick to Pure SV + Verilator proof + vendor-pack for UVM. |
| **No CA-ready cost ledger** | P-DLI reimburses **eligible** heads only; manpower capped at 50% of incentive. | Chart of accounts: manpower vs GPU vs EDA vs IPR vs cloud. |

Product work that **helps appraisal** (already on the Community roadmap): published LoRA tag, auto-SBY after TB gen, two C2S labs, live health endpoint. Product work that **does not** unlock ISM cash: Questa farm, Sky130 in-tree, SPECS paperwork.

---

## 6. Ninety-day filing readiness (no premature ₹15 Cr story)

| Window | Company | Product | Scheme contact |
|--------|---------|---------|----------------|
| Days 1–14 | CIN, cap table memo, DPIIT, Udyam, GST, IP assignment | Do not start VM until Atlas + billing | Email `pmudli@cdac.in`: “Is DLI EDA / P-DLI still open for a verification-IP startup?” |
| Days 15–30 | CA: eligible-spend policy | C2S lab image + `counter_en` recorded demo | Email `chipin@cdac.in` + two C2S CIs from the supported-org table |
| Days 31–60 | Provisional patents | chipsutra.org health + 1 MoU customer | Watch ISM for Semicon 2.0 **category PDFs**; download gazette |
| Days 61–90 | Draft DPR **only after** C-DAC/ISM written path | Letters of use from 2 colleges | If DLI closed: queue Semicon 2.0 Design or Talent **with a university lead** |

---

## 7. Email templates (short)

**C-DAC DLI / ChipIN (startup EDA)**

> Subject: Query — ChipIN EDA access and P-DLI window for Indian verification-IP startup (ChipSutra)  
>  
> We are a domestic company building Indian semiconductor **verification IP** (on-prem LLM + SystemVerilog DV loop; OSS at github.com/sriharshaduppalli/ChipSutra). We complement ChipIN vendor EDA; we do not replace it.  
> 1) Are new **startup/MSME EDA-grid** applications still accepted on chips-dli.gov.in?  
> 2) Is the **P-DLI application window** open, or should we wait for **Semicon 2.0 / ISM** category guidelines?  
> 3) Please point us to the correct form for Design Infrastructure vs Product DLI.  
> Company CIN, DPIIT/Udyam numbers, and a 2-page technical note are attached.

**C2S college**

> Subject: ChipSutra Community lab on ChipIN — 4-week DV copilot pilot  
>  
> Request a pilot: students use your ChipIN Synopsys/Cadence licences for RTL; ChipSutra (local, no RTL leaving campus) generates Pure-SV TB, sim, architecture, and formal properties. We need a letter of use for MeitY/ISM talent discussions. No claim that ChipSutra is vendor sign-off.

---

## 8. Official references (keep this list; prefer these over blogs)

| Document | URL |
|----------|-----|
| ISM home | https://www.ism.gov.in/ |
| DLI home / FAQ / apply | https://www.chips-dli.gov.in/DLI/HomePage · https://www.chips-dli.gov.in/DLI/Faq · https://chips-dli.gov.in/DLI/applyforDLI |
| DLI scheme gazette (2021) | Search egazette **CG-DL-E-21122021-232049** |
| DLI guidelines PDF (30 Dec 2022) | https://www.meity.gov.in/static/uploads/2024/02/Guidelines-for-Design-Linked-Incentive-DLI-Scheme-30.12.2022.pdf |
| C2S / ChipIN | https://c2s.gov.in/ · https://c2s.gov.in/chipin.jsp · https://c2s.gov.in/EDA_Tool.jsp · https://c2s.gov.in/request_for_EDA_Tool.jsp |
| Semicon 2.0 PIB (31 Aug 2026) | https://www.pib.gov.in/PressReleasePage.aspx?PRID=2304963 |
| ISM 2.0 Budget brief (Feb 2026) | https://static.pib.gov.in/WriteReadData/specificdocs/documents/2026/feb/doc202627782101.pdf |
| DLI / ChipIN PIB (Jan 2026) | https://www.pib.gov.in/PressReleasePage.aspx?PRID=2211220 |
| MeitY | https://www.meity.gov.in/ |
| DPIIT Startup India | https://www.startupindia.gov.in/ |
| Udyam | https://udyamregistration.gov.in/ |
| eGazette | https://egazette.gov.in/ |
| ChipSutra launch / honesty | [CHIPSUTRA_ORG_LAUNCH.md](./CHIPSUTRA_ORG_LAUNCH.md), [INDUSTRY_EDA_GAPS.md](./INDUSTRY_EDA_GAPS.md), [SUPPORTED_FEATURES.md](./SUPPORTED_FEATURES.md) |

**Secondary (useful, not official):** KPMG Flash News Semicon 2.0 (Sep 2026) summarises gazette categories and says **category guidelines were still pending** — https://assets.kpmg.com/content/dam/kpmgsites/in/pdf/2026/09/KPMG-Flash-News-Semicon-2.0.pdf — use only as a pointer; copy numbers from the gazette/guidelines when they exist.

---

## 9. Bottom line

1. **You cannot “draw down ISM investment” from this repo today.** You can **apply for ChipIN EDA**, **run C2S pilots**, and **prepare a Design-IP DPR**.  
2. **Semicon 2.0 is now the cash path**: the ISM portal and Pillar 1 guidelines are live (18 Dec 2026). Confirm with ISM / C-DAC in writing whether ChipSutra's product qualifies as semiconductor IP before drafting a DPR.  
3. **Improve the company** (Indian Pvt Ltd, DPIIT, Udyam, IP assignment, live honest demo, two institutional letters) **before** the product wishlist.  
4. Frame ChipSutra as **Indian verification IP on top of ChipIN**, never as a national EDA replacement or a fab applicant.  
5. Have a **CA** sign eligible-spend and domestic-ownership memos. A wrong P-DLI filing wastes the ₹10,000 fee and the appraisal queue.

Design guidelines and the portal are now live (portal URL above). When the **Talent (Pillar 6)** and **R&D (Pillar 5)** guidelines publish, update this file with their forms. Never present the ₹15 crore ceiling as an approval.
