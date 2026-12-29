# PULSE PWA

React + TypeScript + Vite + Tailwind CSS.
Seven views behind password+TOTP auth: live view, Dashboard, Signals, Trading
Journal, Performance, Risk Center and System status. The interface is in French. The `PAPER -- non valide` (not
validated) banner is shown everywhere until a strategy passes the acceptance gate, Porte A (`pulse.api.live_routes.PORTE_A_PASSED`).

## Running it

The API (`docker compose up -d`, from the repo root) must already be running.
Then, in this directory:

```sh
npm install
npm run dev
```

Open <http://localhost:5173>. The dev server proxies `/api/*` to the API
container at `127.0.0.1:8000` (see `vite.config.ts`), so the session cookie
works as same-origin -- no CORS/credentials setup needed in dev.

First login needs a user, created once via the backend CLI (from the repo
root, not here):

```sh
uv run python -m pulse.auth.cli create-user --username <your-username>
```

It prompts for a password and prints a TOTP provisioning URI/secret -- scan
it into an authenticator app (Google Authenticator, Authy, etc.) before
logging in.

## Building

`npm run build` type-checks (`tsc -b`) and produces a static `dist/` via
Vite, including a service worker (`vite-plugin-pwa`) and web manifest for
installability. Nothing in the repo serves `dist/` yet -- for local personal
use, `npm run dev` (or `npm run preview` after a build) is the supported path.
