# Finora frontend

The frontend is a separate server. `server.mjs` serves `public/` and proxies `/api/*` to the backend, so the browser talks to a single origin. It has no npm dependencies and no build step.

```sh
python -B scripts/run_services.py         # application :8000 and web gateway :8080 together
node src/frontend/server.mjs              # frontend only (FINORA_WEB_PORT, FINORA_BACKEND_URL)
```

Open `http://127.0.0.1:8080/`. Pick a merchant in the topbar, or pass `?shop=<merchant id>`.

## File Map

| Location | Responsibility |
|---|---|
| `server.mjs` | Static server for `public/` plus the `/api/*` proxy. Answers 502 when the backend is down. |
| `public/index.html`, `public/assets/` | Static shell and logo. Loads only the core scripts. |
| `public/js/core/` | `window.Finora` namespace, UI config, opt-in diagnostics, `api.js` (backend client), delegated actions. |
| `public/js/boot.js` | Fetches `/api/account` and `/api/merchants/{id}/view`, sets `window.FINORA_DATA`, then loads the remaining modules in dependency order. |
| `public/js/lib/` | DOM-free formatting, escaping, scenario arithmetic and store grouping. |
| `public/js/data/` | The only seam onto `FINORA_DATA` (schema `finora-ui/2`): fixtures adapter, selectors, contract validation. |
| `public/js/state/` | Session state, persisted overrides, scenario selection, hash routing. |
| `public/js/components/` | Shared controls, app chrome (merchant picker), drawer (includes order lookup through the API), hover panels, charts and chat. |
| `public/js/views/` | Overview (`#overview`), recovery (`#recovery`), account and store profile (`#profile`, reads `/api/account` and `/api/merchants/{id}/profile`, saves contact details with `PUT /api/merchants/{id}/contact`). |
| `public/js/views/improvements.js`, `owner-channels.js`, `components/improvement-suggestions.js` | Accountants use `#improvements` for recurring issues, order evidence, COD and sending a reviewed proposal to the shop owner. Owners use `#owner-prevention` to review and acknowledge suggestions and `#owner-prevention/{channel}/plan` for evidence, quote comparison and strategy selection. |
| `public/css/` | Tokens, base, layout, shared components and view rules. |
| `../../tests/frontend/` | Node tests. `fixtures/finora-data.json` is the full bundle exported by `scripts/export_ui_fixture.py`. |

## Data Flow

1. `boot.js` loads one merchant's view from the backend. The backend reads it from its SQLite store.
2. `data/demo-fixtures.js` exposes stores, cases, flows and bills. Views never read `FINORA_DATA` directly.
3. The order lookup panel calls `GET /api/merchants/{id}/orders?q=&state=&page=&size=`. The backend searches and pages all orders of the dataset.
4. Changing the merchant reloads the page with `?shop=`.

Amounts, codes and dates come from the engine release. The frontend only formats them.

## Add a View or Component

1. Write a classic IIFE that receives `window.Finora`. Publish only public functions under `Finora.views` or `Finora.components`.
2. Put data selection in `js/data/` and calculations in `js/lib/`. For new server data, add a backend endpoint and a client function in `core/api.js`.
3. Add the module to the `modules` list in `boot.js`, after its dependencies and before its consumers. For a new view, add its route in `core/config.js` and its render function in `state/router.js`.
4. Run `node tests/frontend/run.mjs`, then open the page through the frontend server.

## Debug

- Open `/?debug=1#overview` (or `localStorage.finoraDebug = '1'`). This shows `[Finora:route|state|data]` logs and runs the data contract check.
- If the backend or its database is unavailable, the page shows an alert with the API error. `GET /api/health` reports the status of both.
- After an engine change, refresh the frontend test fixture with `python -B scripts/export_ui_fixture.py`. The backend recomputes views by itself when `engine_version` changes, or on `POST /api/refresh`.
