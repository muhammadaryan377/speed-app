# Release verification and operations

## Release decision

This branch is a locally verified release candidate. Testing used the Fieldwork storefront, isolated SQLite databases, Chromium, Lighthouse and controlled Shopify API responses. No Shopify theme has been published, no production deployment was performed, and live installation remains unverified.

## Architecture and audit

The starting revision was `cea5c94`. The project runs Python 3.12, SQLite in WAL mode, a Python HTTP service, a browser JavaScript dashboard, Playwright Chromium and Lighthouse. There is no React, TypeScript, React Router or Prisma build in this repository. The existing scanner, image editor, session storage and history services remain the normal entry points. The feature branch adds these components.

| Area | Implementation and evidence |
| --- | --- |
| Theme workspaces | `themes.py` stores the selected source, newly created duplicate, exact file changes, hashes, publication state and audit history. The source and target must differ. Shopify writes check the current target role. |
| Optimizations | `theme-transform.mjs` parses CSS with PostCSS, JavaScript with Terser, and Liquid layouts with Shopify's Liquid HTML parser. The supported Liquid transformation removes adjacent identical literal preconnect or DNS-prefetch tags directly inside a head. Dynamic and conditional hints are preserved. JavaScript keeps names and comments, with compression and mangling disabled. |
| Approval and recovery | The preview digest covers the complete selected file set and both versions of every file. The original content is stored before approval. Read-back verifies writes. Stale files stop the batch. Retrying a write whose result is already present verifies it without sending the write again. Ambiguous writes stay pending until their outcome is established. |
| Theme comparisons | Validation uses every measured URL from the latest successfully completed scoped scan. Each URL is loaded independently on both devices for both themes. Each page must confirm its theme identity. Uncaught script errors and changed form/control counts fail validation. The local fixture also exercises variant selection. Comparisons show measured transfer, LCP and CLS. These checks run under the browser diagnostics profile. |
| Publication | A verified comparison, current file hashes, the exact duplicate name and a merchant action are required. The previous live theme ID and name are recorded. Switching back requires a separate confirmation and verifies the current live identity. |
| Scanner and decisions | URL prefix scope, sitemap/link discovery, bounded transient retries, persisted queue, separate devices and partial-coverage reporting. Issues group repeated resource observations and expose affected pages, evidence, risk, confidence, dependencies and suggested validation. Impact text is qualitative until measured. |
| Image batches | Persistent item-level states for selection, preview, approval, processing and outcome. Known matching settings and content fingerprints detect previously optimized assets. A shared original is backed up once per change. Cross-format output is downloadable. In-place Shopify replacements keep the original format. |
| Storage and operations | Schema changes are additive. A worker processes jobs and periodically prunes sessions, transfers, previews and old results. A per-store 1 GiB limit covers theme file originals/candidates and image backup pairs. Health and scan lifecycle logs support local operational checks. |

## Reproduce local checks

Use Python 3.12 and Node 24 in the repository root.

```sh
python -m pip install -r requirements.txt
python -m playwright install --with-deps chromium
npm ci --ignore-scripts
npm run lint
npm run test:transforms
python -m unittest discover -s tests -v
```

On Windows, use `python -m playwright install chromium`. The local verification environment used an explicit Chromium executable through `CHROMIUM_PATH`. The tests start isolated services and temporary databases. The queue test enqueues 10,000 distinct URLs twice and checks that exactly 20,000 device tasks exist. This measures queue correctness; public-store browser throughput remains unbenchmarked.

For a merchant walkthrough, run `python app.py` and open `http://localhost:8080`. Run a full scan, open **Optimize Website**, select Fieldwork, create a duplicate and choose the stylesheet and catalog script. Inspect their diffs, approve the changes, and start preview validation. Use **Refresh progress** to read the verified measurements. Open **Backup & Recovery** to restore the approved batch. For image batches, select images in **Image Optimization**, prepare the previews, refresh to inspect each before/after pair, then approve the ready items. Restore individual images through **History & Backups**.

## Staging and production procedure

1. Use a separate Shopify development app, database volume and HTTPS hostname for staging. Check out the feature branch. Copy `shopify.app.example.toml` to `shopify.app.toml` and replace its client ID and all example URLs. Keep secrets in the deployment secret manager.
2. Configure `APP_URL` with the exact HTTPS origin, `SHOPIFY_API_KEY` with the client ID and `SHOPIFY_API_SECRET` with the client secret. `CRUX_API_KEY` enables optional real-user origin measurements. Configure the OAuth redirect and webhook routes from the example TOML.
3. Theme writing requires the approved Shopify exemption and read/write theme scopes. With approval, include `read_themes,write_themes` alongside file scopes, configure `ENABLE_THEME_WRITES=1`, deploy that Shopify app configuration and reauthorize the merchant. File-only mode leaves theme changes unavailable. Keep isolated staging and production CLI configurations.
4. On the target Linux host, install Docker and Compose. Use a reverse proxy with TLS, request limits and an upstream pointing to the loopback port in `compose.yaml`. Enable the Chromium user namespace sandbox on the host. Run one service instance with the persistent volume. Configure service restart and external monitoring on that host.
5. Back up the stopped service's persistent volume before upgrading. For an existing installation, preserve the SQLite database, its WAL/SHM companions, browser captures and file backups together. Deploy the application with `docker compose up -d --build`. Check `docker compose ps`, `docker compose logs --tail=100` and `curl --fail https://YOUR_HOST/healthz`. New tables and indexes are created at startup. Run `shopify app deploy` only in the CLI configuration linked to the intended store app.
6. Complete a development-store installation, token rotation, duplicate create, verified file write, preview identity check, and backup restore. Use a disposable image for Shopify file processing. Check an interrupted write and a merchant edit conflict. Exercise theme editor, collection filters, product variants, populated cart, consent and installed integrations. A trained merchant must separately authorize any live theme publication or switch-back.
7. For production, obtain approval, use a separate production app configuration and secrets, pin the accepted revision or image, and repeat the health and sandbox checks. Monitor failed scans, processing backlog, disk usage and pending writes. If application rollback is needed, stop the service and restore the prior **matching** code and volume snapshot. Theme rollback and application rollback have separate state and approval flows.

## Current boundaries

- Theme API behavior, eligibility and the Shopify approval itself require a connected development store. The guarded publication and switch-back sequence have contract tests with controlled responses. Store-wide authenticated customer journeys, real app embeds and checkout require merchant testing.
- Incomplete discovery or failed pages produce partial or failed scans. Coverage describes discovered, scoped, accessible URLs. Lighthouse measurements are synthetic. CrUX needs eligible traffic. Paired preview measurements do not prove a commercial conversion or field-vitals improvement.
- The worker is single-process. Large active scans can delay theme checks, image batches and new scans. The dashboard still transfers the latest scan's observations together. Multi-replica operation and large-catalog UI latency need further engineering and load testing.
- Automatic code changes have narrow eligibility. Removing arbitrary JavaScript/CSS, rewriting a Liquid loop, changing script order or disabling an integration requires dependency and interaction evidence beyond page-load coverage. The app gives review guidance for these cases.
- The app backs up files it changes. A Shopify duplicate supplies the full theme copy. This release does not provide an off-site ZIP archive of every theme asset. Remote writes have a time window between the last role/hash check and Shopify accepting a mutation. Changes with uncertain external outcomes may require operator reconciliation.
- Expired transfers and sessions are pruned. Standalone image previews expire after one day. Completed/abandoned preview batch metadata expires after 30 days. Old finished scans become eligible after 90 days, with the latest retained. Recovery-critical in-flight and applied content stays available. The 1 GiB quota excludes scan captures, audit metadata and host snapshots. Set an independent disk alert.
- Automated tests cover selected tenant and consent boundaries, request origin checks, private-address rejection, backing data integrity and recovery. Independent security assessment, merchant billing, App Store review, operational restore drills, managed monitoring, and production deployment verification remain outstanding.
- This environment had no Docker-compatible container engine. Local source execution and the real browser workflows were exercised. The CI definition includes a container build and health probe for an environment with Docker.

## Local acceptance evidence

The initial feature-branch verification passed 27 Python tests, two Node transformation tests and ESLint. The paired preview exercise covered six fixture pages on mobile and desktop against both theme versions, for 24 measurements. The queue test scheduled 20,000 distinct page/device jobs. It did not time 20,000 browser audits.

Counting each of the 21 acceptance criteria equally, 13 were demonstrated locally (62%, rounded). These cover theme selection and duplication, separate device measurements, evidence-backed issues, recommendations, multiple fix selection, preview, duplicate-only application, independent image processing, backup checksums, rollback, comparative reporting and automated tests. The other eight require more evidence for store connection, production-scale scanning, ambiguous recovery, merchant journeys, security, database reliability, hosted CI and deployment. This score describes the local evidence and does not predict live performance.

## Recovery, coverage and verdicts

- In History & Backups, open an interrupted theme workspace and select **Check change status**. Each file is read from the unpublished duplicate and compared with the saved source and approved checksums. The app records the observation. A delayed request remains unresolved while the previous version is still visible. Conflicts preserve the external file. Status checks never submit another write.
- Scanner and Reports show coverage of the most recent scan separately for mobile and desktop. Discovered pages include eligible storefront URLs and deduplicated skips for restricted routes and paths outside the configured scope. External destinations and static assets are outside page discovery. Historic scans without skip tracking display an unknown count. Retrying one failed row or all failed rows preserves successful measurements and does not repeat link or sitemap discovery.
- For new theme validations, each page/device/theme combination is loaded three times. Six pages across two devices and two themes produce 72 browser loads. The report shows median LCP, CLS and transferred bytes. A direction is reported only when the observed ranges are separated by more than 100 ms, 0.01 or zero bytes, respectively. A small total spread is labeled no material change. Overlapping or inconclusive ranges are labeled too variable to call. Missing, failed or legacy single observations are labeled insufficient evidence. These are practical lab thresholds, not statistical confidence intervals.
- Source size changes are available per file. Storefront comparisons describe the approved batch. To measure the effect of one fix in isolation, validate a single-file workspace.
