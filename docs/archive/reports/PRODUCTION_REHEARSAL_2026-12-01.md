# Production Rehearsal — 2026-12-01

Historical record of the release-readiness rehearsal (ROADMAP Phase 10). Not a source of truth.

## Setup

- Images rebuilt from the working tree with `next@16.4.6`, `pillow==13.0.0` and the other upgrades below.
- `compose.prod.yaml` plus `deploy/compose.rehearsal.yaml` on Docker Desktop, `SITE_DOMAIN=localhost` (Caddy local CA), `APP_ENV=production`, `AUTH_MODE=session`, `REGISTRATION_MODE=invite`, `EMAIL_VERIFICATION_REQUIRED=true`, fake vision, detector, weather and try-on providers, SMTP to Mailpit `v1.34.0`.
- Data: `backups/fashion-stylist-local-20261130T165817Z.tar` from `deploy/package_local_data.sh` (local SQLite and image folder; 929 rows in 23 tables, 177 objects, none missing).

## Results

| Check | Result |
| :--- | :--- |
| `up -d --build --wait` | Every service healthy; `migrate` and `minio-init` exited 0 |
| `deploy/restore.sh` with the packaged archive | Checksums verified, 177 objects imported, counts match the manifest (6 users, 88 wardrobe items, 177 live media assets, 24 outfits) |
| `set_user_credentials.py` for the female demo user | Sign-in 200 over HTTPS; `/auth/me` shows the account verified |
| Demo wardrobe | `GET /wardrobe/items` total 31; a crop image streams as PNG with `Cache-Control: private, max-age=3600` |
| Try-on render (fake provider, preset model) | 200, `virtual_tryon`; its image streams with `Cache-Control: no-store` |
| Registration with an invite code | 201, `verification_required=true`; sign-in before verification 403 |
| Verification email | Delivered to Mailpit from `no-reply@localhost`, link `https://localhost/verify-email?token=…`; verify 200 signs in; the same token again 400 |
| Password reset email | Delivered; reset 200; sign-in with the new password 200; the earlier session 401 |
| Public routes | `/welcome`, `/privacy`, `/login`, `/register`, `/verify-email` 200; `/api/v1/system/*` 404; HTTP redirects to HTTPS (308); HSTS, `X-Frame-Options: DENY`, `Referrer-Policy` present |
| Teardown | `down -v --remove-orphans`; temporary `.env.production` deleted |

## Findings fixed during the rehearsal

- The first verification email failed with `SMTPNotSupportedError`: the settings template carries a placeholder `SMTP_USERNAME`, so the API tried to authenticate against Mailpit, which offers no authentication without TLS. `deploy/compose.rehearsal.yaml` now clears `SMTP_USERNAME` and `SMTP_PASSWORD`. The production path is unaffected; a real provider requires the login.
- `deploy/restore.sh` restarts the stack from `compose.prod.yaml` alone, dropping the rehearsal override; `deploy/README.md` now says to run the override `up` again after a restore.
- Docker Desktop stopped once during the restore (engine pipe EOF) and was restarted; the restore was rerun from the start.

## Test suites and scans on the same code

- Backend `python -m pytest -q`: SQLite 1067 passed; PostgreSQL 16.15 (`TEST_POSTGRES_URL`) 1061 passed, 6 `sqlite_only` skipped.
- Frontend: `npx vitest run` 164 passed, `npm run lint` clean, `npm run type-check`, `npm run build`.
- `npm audit`: 0 vulnerabilities after `next` and `eslint-config-next` 16.3.4 → 16.4.6 (critical advisories), `vitest` 4 → 5.1.2, `@playwright/test` 1.65.1, a `source-map-js` override, and in-range updates of `vite`, `zod`, `brace-expansion`, `minimatch` and `typescript-eslint`.
- `pip-audit -r backend/constraints.txt`: 0 known vulnerabilities after `pillow` 12.3.0 → 13.0.0, `urllib3` 2.7.0 → 2.8.0, `certifi` 2026.10.18 and `langgraph-sdk` 0.4.6.
