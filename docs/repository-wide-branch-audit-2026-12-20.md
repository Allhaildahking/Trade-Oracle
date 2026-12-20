# Repository-wide branch and release audit

Audit date: 2026-12-20  
Repository: `Allhaildahking/Trade-Oracle`  
Default branch: `main`

## Merge results

| PR | Target | Result |
|---|---|---|
| #31 — PostgreSQL and workflow hardening | `integration/vibe-trading-platform` | Squash-merged as `40708f6` |
| #30 — Vibe-Trading platform | `main` | Squash-merged as `b637a30` |

Both PRs are merged. The repository has **zero open PRs**.

The integration branch was squash-merged, so its commit graph now appears diverged from `main` even though the platform work is in the default branch. The refreshed economic-calendar feed from `main` was preserved during the merge. Do not merge the integration branch again.

## Branch inventory

The audit inspected 27 branches. The older branches below map to already-merged PRs; their work is present in `main` and must not be merged again.

| Branch | Merged PR |
|---|---:|
| `chore/update-github-actions` | #7 |
| `claude/demo-auto-trading` | #6 |
| `feat/broker-protection-lifecycle-reconciliation` | #15 |
| `feat/frontend-analysis-reasons` | #25 |
| `feat/full-audit-safety-frontend` | #13 |
| `feat/read-only-mt5-lifecycle-audit` | #18 |
| `feat/technical-first-engine` | #9 |
| `feat/trend-following-audit` | #11 |
| `fix/broker-volume-preflight` | #20 |
| `fix/fail-closed-news-outage` | #22 |
| `fix/free-news-provider-mt5-gold-symbol` | #8 |
| `fix/gdelt-transient-response-recovery` | #27 |
| `fix/halt-on-close-errors` | #23 |
| `fix/lifecycle-history-fail-closed` | #16 |
| `fix/mt5-close-retcode-safety` | #14 |
| `fix/mt5-deal-position-verification` | #17 |
| `fix/mt5-reversal-and-deal-accounting` | #19 |
| `fix/news-outage-scope-per-instrument` | #28 |
| `fix/position-ownership-guard` | #21 |
| `fix/rejected-confirmation-scan` | #29 |
| `fix/scan-warning-reporting` | #10 |
| `fix/sell-executable-protection-pricing` | #26 |
| `fix/stop-preserves-weekend-risk-management` | #24 |
| `fix/windows-tzdata` | #12 |

Code spot-checks against `main` confirmed the current implementation already contains the MT5 lifecycle reconstruction, reversal-volume validation, broker volume-step preflight, SELL-side protection checks, read-only lifecycle audit, GDELT transient retry, instrument-scoped news outage behavior, scan warning reporting, timezone dependency and frontend analysis-reason changes. Several old branch files are shorter snapshots of code that has since evolved on main.

The all-instrument fail-closed news outage branch (#22) was superseded by the later instrument-scoped policy (#28): gold is blocked when its news dependency fails, while FX scans continue because those instruments do not use GDELT sentiment in their scoring path. Do not revert to the older all-instrument block.

## Stale release and orphan refs

- `integration/vibe-trading-platform`: PR #30's code was squash-merged into `main`. This branch is now a historical release ref and should be pruned after confirming nobody needs its pre-squash history.
- `audit/postgres-release-hardening`: PR #31's code was merged through integration and then into `main`. Its temporary Render preview is suspended; the branch is a prune candidate.
- `feat/vibe-trading-integration`: 71 commits behind `main`, zero commits ahead, and no PR. It contains no unique work and is a prune candidate.
- The 23 older branches listed above correspond to merged PRs and are also prune candidates.

Branch deletion is not exposed by the connected GitHub operations used for this audit. These refs have **not** been deleted or force-updated. All inspected branch refs were unprotected; `main` still needs branch protection / required status checks configured in GitHub.

## Hardening merged

- PostgreSQL storage backend selected by `DATABASE_URL`; SQLite remains for local development.
- Production mode refuses to start without `DATABASE_URL`, preventing silent fallback to ephemeral SQLite.
- PostgreSQL HTTP integration test covers registration, login, duplicate-email rejection, tenant isolation, research persistence, paper-account writes and cascading cleanup.
- Integrity-error handling is portable across SQLite and PostgreSQL.
- Walk-forward turnover now accumulates traded notional and normalizes turnover multiples.
- Manual paper-order close is conditional and atomic.
- Concurrent paper-strategy monitor updates acquire a database write/row lock before reading mutable state.
- Queued/running Alpha Zoo jobs are marked failed after a process restart rather than remaining stuck.
- Startup validates `VIBE_TRADING_HOME` is outside the repository and creates the configured directory.
- Factor validation rejects multiple intraday bars on the same UTC day in daily OHLCV input.
- Dynamic frontend HTML escaping includes single quotes.

## Verification completed

- GitHub CI on the combined integration branch: **366 passed, 2 skipped**; separate PostgreSQL HTTP integration: **1 passed**.
- Vibe-Trading runtime workflow: **478 Alpha Zoo factors loaded**, zero registry failures, CLI passed, equal-volatility optimizer passed, Yahoo provider smoke returned 10 AAPL daily bars in USD, frozen factor-validation tests **8 passed**.
- The merged Render integration preview uses the separate Neon PostgreSQL project, has `VIBE_TRADING_HOME=/tmp/trade-oracle-vibe`, completed startup, and returned HTTP 200 from `/api/v1/health`.
- The Neon database currently contains zero users, sessions and paper accounts. No prior ephemeral SQLite user data was copied.
- Temporary PR #31 Render preview is suspended. The PR #30 integration preview is the sole Trade Oracle app service using this Neon database.

## Remaining production gates

- Register/login and persistence across an actual Render redeploy still need a user-facing smoke test. CI validates the HTTP flow against PostgreSQL, but the hosted Neon database is intentionally empty.
- Configure verified database backups and restore drills.
- Add login rate limiting, email verification and password recovery.
- Protect `main` with required checks and review rules.
- The Alpha Zoo worker and restart-recovery model assumes one active Trade Oracle service instance. Do not scale to multiple app instances against the shared database until a distributed worker/lease design is implemented.
- No frozen user strategy manifest and sufficient historical dataset have been supplied, so no strategy-specific stress result or paper-performance claim is made.
- No live broker execution is enabled or authorized. No live performance or profitability claim is made.
