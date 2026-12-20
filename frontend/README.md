# ChipSutra Portal Frontend

React 19 + Vite 7 + Tailwind CSS portal for ChipSutra verification workflows (RTL upload, UVM/SVA/SV generation, simulation, coverage closure, waveform viewer, and sign-off reports).

## Scripts

Run from `frontend/` using Yarn (`corepack enable`):

- `yarn start` (or `yarn dev`) — start the Vite dev server on `http://localhost:3000`
- `yarn build` — build production static assets into `frontend/build/`
- `yarn preview` — serve the built `frontend/build/` output locally

## Environment Variables

Both `VITE_*` and `REACT_APP_*` prefixes are supported:

- `REACT_APP_BACKEND_URL` / `VITE_BACKEND_URL` — ChipSutra API origin (default local: `http://localhost:8001`)
- `PUBLIC_URL` — optional base path when mounting under a subpath (e.g. `/portal` for GitHub Pages preview)
