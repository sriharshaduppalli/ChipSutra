# ChipSutra marketing site

Static, dependency-free landing page (one HTML file, inline CSS, a few SVG/PNG assets).
No external fonts or scripts, no tracking. A small stdlib-only script assembles the deployable folder.

```
site/
  index.html          the whole page (uses __SITE_URL__ / __APP_URL__ placeholders)
  404.html            not-found page
  favicon.svg
  og-image.png        1200x630 social card (regenerate: python site/assets/make_og.py)
  robots.txt
  .nojekyll
  assets/logo.svg
  build_site.py       assembles + validates the Pages artifact
```

## Preview locally

```powershell
python site/build_site.py --out _site --site-url http://localhost:8080/
cd _site; python -m http.server 8080   # http://localhost:8080
```

Add `--portal frontend/build` (after `yarn build` with `PUBLIC_URL=/portal`) to include the portal preview.

## How it is hosted (GitHub Pages, free)

`.github/workflows/pages.yml` deploys on every push to `main` that touches `site/` or `frontend/`:

| Path | Content |
|---|---|
| `/` | this marketing site |
| `/portal/` | React portal preview (needs an API to log in; not indexed) |

Pull requests build and validate the same artifact (broken links, unresolved placeholders) without deploying.

**One-time setup:** repo **Settings → Pages → Build and deployment → Source: GitHub Actions**
(already set). The site is then live at `https://sriharshaduppalli.github.io/ChipSutra/`.

### Optional repository variables

Set under **Settings → Secrets and variables → Actions → Variables**.

| Variable | Effect when set | When unset |
|---|---|---|
| `PUBLIC_APP_URL` | Buttons say "Launch app" and link to it; footer shows the host | Buttons say "Get started" and link to the README quick start. The page never links to an app that is not live. |
| `PAGES_CUSTOM_DOMAIN` | Site is served from that domain (writes `CNAME`, canonical and social URLs follow) | Served from the `github.io` project URL |
| `PUBLIC_API_URL` | API used by the portal preview | `https://api.chipsutra.org` |

### Going live on your own domain

1. Decide which hostname the **site** owns and which the **app** owns. Suggested: site on
   `www.chipsutra.org`, app on `app.chipsutra.org` (or the apex), so one does not shadow the other.
2. DNS: `CNAME www -> sriharshaduppalli.github.io`. If Cloudflare proxies it, set SSL mode to **Full**.
3. Set `PAGES_CUSTOM_DOMAIN=www.chipsutra.org` and, once the app is reachable over HTTPS,
   `PUBLIC_APP_URL=https://app.chipsutra.org/`, then re-run the workflow.
4. Settings → Pages → tick **Enforce HTTPS** once the certificate is issued.

## Content rules (keep the site credible)

- No invented customers, testimonials, logos, revenue, or user counts.
- No claim of government-scheme approval, grant, or endorsement unless there is a written sanction.
- Keep the "not vendor sign-off" and claim-label language in line with `docs/SUPPORTED_FEATURES.md`.
- Don't state the company's legal form (Pvt Ltd, DPIIT, Udyam) until those registrations exist.
- Every figure on the page is taken from `README.md`, `ROADMAP.md` and `docs/SUPPORTED_FEATURES.md`; re-check
  the "Illustrative flow" panel and the stats strip whenever the product changes.
