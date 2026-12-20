# Repository-wide branch and release audit

Audit date: 2026-12-20  
Repository: `Allhaildahking/Trade-Oracle`  
Default branch: `main`

## Release branches

| Ref | State at audit | Decision |
|---|---|---|
| `main` | Default branch, head `fe7fb9f` | Production source; preserve. |
| `integration/vibe-trading-platform` | Head `1645898`; 237 commits ahead of main and 4 behind | Active platform release candidate in PR #30. |
| `audit/postgres-release-hardening` | Head `47d9bdb`; PR #31 | Active hardening candidate; keep until PostgreSQL and end-to-end checks pass. |

The only file-level change unique to current `main` relative to the integration branch is the economic-calendar feed refresh in `calendar/calendar.json`. The integration branch does not contain a competing code change to that file; preserve the refreshed main-branch feed when the platform PR is merged.

## Older branches

The following branches map to closed, merged PRs. Their work has already landed in `main`; they must not be merged again.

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

Code spot-checks against `main` confirmed that the current implementation already contains the MT5 lifecycle reconstruction, reversal-volume validation, broker volume-step preflight, SELL-side protection checks, read-only lifecycle audit, GDELT transient retry, instrument-scoped news outage behavior, scan warning reporting, timezone dependency and frontend analysis-reason changes. Several old branch files are shorter snapshots of code that has since evolved on main.

The all-instrument fail-closed news outage branch (#22) was superseded by the later instrument-scoped policy (#28): gold is blocked when its news dependency fails, while FX scans continue because those instruments do not use GDELT sentiment in their scoring path. Do not revert to the older all-instrument block.

## Stale orphan

- `feat/vibe-trading-integration`: 71 commits behind `main`, zero commits ahead, and no open PR. It has no unique changes to merge and is a deletion candidate.

## Cleanup decision

- Keep PR #30 and PR #31 as the only active release PRs.
- Do not bulk-merge the old branches: their associated PRs are already merged.
- Do not force-update stale refs to hide history.
- Branch deletion is not exposed by the connected GitHub operations used for this audit. The merged historical branches and the stale orphan are therefore documented as prune candidates, not falsely reported as deleted.
- All listed branch refs were unprotected at the time of inspection.

## Additional hardening performed in PR #31

- PostgreSQL storage backend selected by `DATABASE_URL`, with SQLite retained for local development; production mode now refuses to start on ephemeral SQLite if `DATABASE_URL` is missing.
- Portable integrity-error handling and a PostgreSQL HTTP integration test covering registration, login, duplicate-account rejection, tenant isolation, research writes and cascading cleanup.
- Corrected walk-forward turnover to accumulate traded notional and normalize turnover multiples.
- Conditional atomic manual paper-order close.
- Row-level/write-lock serialization for concurrent paper-strategy monitor updates.
- Startup recovery marks queued/running Alpha Zoo benchmark jobs as failed after a process restart instead of leaving them permanently stuck.
- Startup validates `VIBE_TRADING_HOME` is outside the repository and creates the configured directory when absent.
- Factor validation rejects multiple intraday bars on the same UTC date instead of treating them as daily OHLCV observations.
- Escaped single quotes in dynamic HTML rendering to protect single-quoted attributes.
- Strategy readiness documentation refreshed.

## Deployment topology note

- The Alpha Zoo worker and restart-recovery logic are process-local and assume one active Trade Oracle service instance. PR #31 and PR #30 previews temporarily share the same Neon project. Suspend the PR #31 preview before the merged PR #30 preview becomes the sole writer; do not run multiple app instances against this shared database until the job queue has a distributed lease/worker design.

## Remaining release gates

- PostgreSQL CI integration test must pass on the latest PR #31 head.
- Latest preview deploy must finish and health-check successfully.
- Fresh registration/login and persistence across a redeploy must be verified on the live preview.
- `VIBE_TRADING_HOME=/tmp/trade-oracle-vibe` and the shared Neon `DATABASE_URL` are now configured on the PR #30 integration preview (without triggering a premature deploy). Startup creates the directory and rejects paths inside the repository; verify benchmark availability after the PostgreSQL hardening code is merged and deployed.
- Add/verify backup and restore procedures, login rate limiting, email verification and password recovery before production.
- No frozen strategy manifest and sufficient historical dataset have been supplied, so no strategy-specific stress result or paper-performance claim is made.
- No live broker execution is authorized.
