# Final repository and demo audit

Audit date: 2027-01-01  
Repository: `Allhaildahking/Trade-Oracle`  
Default branch: `main`

## Merge state

- PR #30 (Vibe-Trading platform integration) is merged into `main`.
- PR #31 (PostgreSQL and paper-workflow hardening) was merged into
  `integration/vibe-trading-platform` and included in the PR #30 integration.
- PR #32 (desktop/mobile workspace redesign) is merged into `main`.
- At the start of this audit there were no open pull requests. The documentation-only audit is now proposed as PR #33; no application-code PR was open.
- The `main` tip used as the audit baseline is
  `c3267694165140ba345b952c9e8fc42f2b1f042a`; it contains the later
  economic-calendar refresh after the PR #32 merge.

The integration and hardening branches were squash-merged. Their Git histories
therefore appear diverged from `main`; the current GitHub compare reports
hundreds of commits ahead/behind even though their delivered code is present
in the default branch. Do not merge `integration/vibe-trading-platform` or
`audit/postgres-release-hardening` again. Treat them as historical refs, not
release candidates. The older `feat/vibe-trading-integration` branch is also
stale and has no unique work according to the prior branch audit.

## CI and code verification

- The final PR #32 head commit
  `90ddd3c8998f00772f5f62e1fc7df5b3b6ff3d67` has a successful GitHub Actions
  run (run `51681040364`).
- All CI steps succeeded: dependency installation, Ruff lint, Node syntax
  check, full pytest suite and PostgreSQL storage integration.
- The PR #31 hardening run previously recorded 366 passed, 2 skipped, plus
  one PostgreSQL HTTP integration test passed.
- The prior Vibe runtime verification recorded 478 Alpha Zoo factors loaded,
  zero registry failures, CLI and equal-volatility optimizer checks passed,
  and a 10-bar Yahoo AAPL provider smoke. Ten bars are a connectivity smoke,
  not sufficient history for strategy evaluation.
- The current main-branch calendar refresh completed successfully and the
  Render main-preview deployment for the current main tip completed
  successfully.

## Render services observed

### Main demo preview

- Service: `trade-oracle-main-preview`
- Branch: `main`
- Plan: free; one instance; automatic deploys enabled; PR previews disabled.
- Current deploy for `c3267694165140ba345b952c9e8fc42f2b1f042a` completed
  successfully on 2027-01-01.
- Render application logs show repeated `GET /api/v1/health` responses with
  HTTP 200 after that deploy.
- The service environment variable list includes `APP_ENV`,
  `TRADE_ORACLE_DATABASE` and `VIBE_TRADING_ENABLED`, but not
  `DATABASE_URL`. Since production startup requires `DATABASE_URL`, this
  healthy instance is using the non-production SQLite path. No attached
  persistent disk was shown in the service configuration. Treat its user
  data as potentially ephemeral; do not rely on it for durable accounts or
  paper-trading history until persistent storage is configured and tested.

### Historical integration preview

- Service: `trade-oracle-pr30-preview`
- Branch: `integration/vibe-trading-platform`
- It remains active and has `DATABASE_URL` and `VIBE_TRADING_HOME`
  configured. It is a historical integration preview, not the current
  `main` demo. Do not merge its branch again.
- Service: `trade-oracle-pr31-preview` is suspended.

The public web fetch used in this audit could not independently retrieve the
Render health endpoint; the HTTP 200 evidence above comes from Render's own
application logs. No authenticated registration/login/paper-trade flow or
persistence-across-redeploy smoke test was performed against the hosted
main-preview.

## Findings and release gates

### Fixed in this audit

- Corrected `docs/platform-api.md`: it now documents PostgreSQL via
  `DATABASE_URL`, the production fail-closed rule, SQLite's local-only
  purpose, the single-instance worker constraint and the actual current
  feature boundaries.
- Corrected `docs/vibe-trading-integration.md`: it no longer incorrectly
  lists PostgreSQL migration as unfinished and distinguishes Oracle's native
  factor-strategy workflow from the limited Vibe runtime adapter.

### Still open; do not call production-ready

1. **Main branch protection is disabled.** GitHub reports `main` as
   unprotected with no required status checks. Configure required CI checks
   and review rules before accepting production changes.
2. **Main demo storage is not durable.** Configure a dedicated PostgreSQL
   `DATABASE_URL` or a confirmed persistent SQLite disk, then test
   registration, login, paper writes and data survival across a redeploy.
   Do not copy the integration preview's database URL blindly; keep demo
   storage isolated unless an explicit migration is planned.
3. **Account security is incomplete.** Add login/registration rate limiting,
   verified-email flow, password recovery and secret rotation before public
   production use.
4. **Database recovery is unproven.** Configure automated backups and run a
   restore drill.
5. **Strategy evidence is insufficient.** No user-supplied frozen strategy
   manifest and adequate point-in-time multi-symbol dataset were available.
   No strategy-specific stress-test or paper-performance result is claimed.
6. **Paper automation is not autonomous market ingestion.** The factor
   monitor accepts client-submitted daily bars; independent market polling,
   stale-data handling and reconciliation remain outstanding.
7. **Multi-instance scaling is not ready.** Keep one app instance until
   distributed worker leases/coordination are implemented.
8. **Broker validation is separate.** The MT5 demo path still requires
   verification against a connected Windows demo terminal. No live broker
   execution is enabled or authorized.

## Final decision

**GO for controlled demo/research and simulated paper testing, subject to
confirming the main-preview data persistence before creating data you need
to keep. NO-GO for production deployment or real-money trading.**

A green CI run and a healthy endpoint establish basic software/deployment
checks only. They do not establish profitable strategies, reliable broker
execution, durable hosted user data or production security.
