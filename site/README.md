# ChipSutra marketing site

Static, dependency-free landing page (one HTML file, inline CSS, a few SVG/PNG assets).
No build step, no external fonts or scripts, no tracking.

```
site/
  index.html          the whole page
  404.html            not-found page
  favicon.svg
  og-image.png        1200x630 social card (regenerate: python site/assets/make_og.py)
  robots.txt
  .nojekyll
  assets/logo.svg
```

Preview locally:

```powershell
cd site
python -m http.server 8080   # http://localhost:8080
```

## Deploying on GitHub Pages (free)

**Do not enable Pages on this repo from the `site/` folder.** This repo already publishes the
React portal through `.github/workflows/pages.yml`, and GitHub allows one Pages site per repo.
Use one of these instead:

### Option A — separate repo (recommended, zero risk to the portal)

1. Create a public repo, e.g. `sriharshaduppalli/chipsutra-site`.
2. Copy the *contents* of `site/` to the repo root and push to `main`.
3. Repo **Settings → Pages → Build and deployment → Deploy from a branch → `main` / `/ (root)`**.
4. Live at `https://sriharshaduppalli.github.io/chipsutra-site/`.

Or name the repo `sriharshaduppalli.github.io` to serve from `https://sriharshaduppalli.github.io/`.

### Option B — a subdomain such as `www.chipsutra.org`

Same as Option A, then in that repo **Settings → Pages → Custom domain**, and add a DNS `CNAME`
record from the subdomain to `sriharshaduppalli.github.io`. Leave the apex/app domain alone until you
have decided which of marketing site vs. app owns it.

### After deploying

- In `index.html`, change `og:image` (and optionally add `og:url` / `<link rel="canonical">`) to the
  **absolute** URL of the deployed site, so link previews on LinkedIn/X/WhatsApp pick up the card.
- Re-check the "Illustrative flow" panel and the stats strip whenever the product changes. Every figure
  on the page is taken from `README.md`, `ROADMAP.md` and `docs/SUPPORTED_FEATURES.md`.

## Content rules (keep the site credible)

- No invented customers, testimonials, logos, revenue, or user counts.
- No claim of government-scheme approval, grant, or endorsement unless there is a written sanction.
- Keep the "not vendor sign-off" and claim-label language in line with `docs/SUPPORTED_FEATURES.md`.
- Don't state the company's legal form (Pvt Ltd, DPIIT, Udyam) until those registrations exist.
