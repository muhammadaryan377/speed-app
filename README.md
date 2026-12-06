# Speed App

A Shopify storefront performance workbench with a working local catalog and a standalone merchant application. Scan a store on mobile and desktop, inspect the evidence, preview smaller images, apply an approved replacement, compare measurements, and restore the original.

![Overview with measurements from the local Fieldwork catalog](docs/overview.webp)

[View the mobile image library](docs/mobile-images.webp). Use **Jump to** or **Ctrl/Cmd + K** to find any screen.

[Theme workflow, release evidence and deployment instructions](docs/release-verification.md)

## Run on Windows, macOS, or Linux

With Docker Desktop or Docker Engine and Compose installed, run:

```sh
git clone https://github.com/muhammadaryan377/speed-app.git
cd speed-app
docker compose up --build
```

Open **http://localhost:8080**. With no Shopify credentials, the app creates a private test catalog named Fieldwork. Select **Run storefront scan**. The catalog contains six pages, yielding twelve mobile and desktop tasks. Measurements populate as the worker finishes each page. Images, findings, reports, and backups are generated locally. The named volume persists them across restarts. Stop with `docker compose down`.

For a first walkthrough, open **Image Optimization**, choose the field jacket, generate a preview and approve it. Run a second scan, compare both runs in **Reports & Analytics**, then restore the original in **History & Backups**. Original images are shared between fixture pages.

## Run from source

Requires Python 3.12+, Node 22.19+, npm, and Chromium. From the repository root:

```sh
python -m pip install -r requirements.txt
python -m playwright install chromium
npm ci
python app.py
```

On Linux install browser system libraries with `python -m playwright install --with-deps chromium`. Set `CHROMIUM_PATH` only to override the Playwright-managed executable. Use a dedicated directory or volume for `SPEED_DATA`. Run one app process per database and volume. A threaded HTTP service and one persistent scan queue share SQLite in WAL mode.

## Merchant screens

| Screen | Working features |
| --- | --- |
| Overview | Current coverage, measured LCP, CLS and network transfer per page, priority findings, device selection |
| Scanner | Sitemap and link discovery, homepage/product/collection/cart/blog/search URLs, separate mobile and desktop jobs, failed-task retry, daily or weekly scheduling, automatic queue recovery on restart |
| Performance Issues | Page-specific evidence, resource URL, device profile, severity, and next action |
| Optimize Website | Select and duplicate a theme, preview exact file changes, approve a batch, validate both versions and review publication |
| Image Optimization | Shopify image inventory, original and optimized previews, compression, resize, format export, shared-asset approval and conflict detection |
| Reports & Analytics | Page/device-matched scan comparison, Lighthouse Core Web Vital lab diagnostics and TBT, transfer, JS CPU, blocking stylesheet timing, request counts, optional origin-level CrUX field data |
| Scan Results | Measurements for individual historical scans and page/device pairs |
| Backup & Recovery | Theme audit history, conflict-checked file rollback and approved publication recovery |
| History & Backups | Change status, saved originals, source fingerprint checks, restore and asynchronous Shopify verification |

## Connect a Shopify development store

1. Create a standalone app for the development store in the Shopify Dev Dashboard. Provision an HTTPS host that can reach Shopify and run a sandboxed Chromium worker. Use a persistent volume. The local test catalog is disabled in hosted mode.
2. Copy `shopify.app.example.toml` to `shopify.app.toml`. Replace the example client ID and HTTPS host. Register the exact application URL, callback URL, file scopes and webhook subscriptions from that file. Deploy the configuration and optional responsive media theme extension using the Shopify CLI for your app.
3. Set `APP_URL`, `SHOPIFY_API_KEY` (client ID), and `SHOPIFY_API_SECRET` (client secret) on the server. For Compose these can be set in a local `.env`. Set `CRUX_API_KEY` to enable Chrome UX Report lookups. Keep credentials out of Git.
4. Install the app on the development store. The standalone OAuth flow stores encrypted expiring offline credentials, rotates refresh tokens and issues a scoped browser session. Open **Image Optimization → Refresh library** to load Shopify Files.
5. Test an approved replacement of a disposable image. Shopify fetches the candidate via a short-lived transfer URL and processes it asynchronously. **Check status** verifies the original source bytes before the record becomes applied or restored. A changed asset blocks restore. An ambiguous write stays pending for verification.
6. In the theme editor, add **Responsive image** to an app-block-compatible section. Select an image, placement and display width. Preview on desktop and mobile before saving. The block serves responsive widths and sets loading priority for its own image.

Development-store acceptance should cover installation and token refresh, file processing, uninstall cleanup, and the theme extension in a real theme. Production hosting must allow Chromium's sandbox; keep the service behind a TLS reverse proxy with request limits. Public distribution, billing, availability monitoring and App Store review are separate release work.

## Measurement model

The worker discovers the storefront sitemap and same-origin links and queues each eligible URL once for each device. Tracking parameters collapse into the page URL; recognized search, variant, pagination and filter states remain distinct. Protected pages, checkout, account routes and action URLs are outside scan scope. Coverage depends on storefront access. The cart and search URLs are loaded as public pages. Logged-in and populated-cart journeys require additional configuration.

Each task collects network transfer, browser execution, DOM, rendered images, fonts and loading evidence, then runs Lighthouse's mobile or desktop performance profile. Configure `SPEED_MEASUREMENTS=3` to store the median of three Lighthouse runs per URL and device; the default is one. Runs with different measurement profiles are excluded from matched comparisons. CSS blocking timing sums durations and may include overlapping requests. Set `SPEED_LIGHTHOUSE=0` for faster browser-only diagnostics. TBT remains unavailable in this mode. CrUX requires an API key and eligible traffic. It covers real users at the origin's 75th percentile, including INP.

## Ownership and approvals

File access is the default. The duplicate-theme workflow requires separately enabled and approved theme scopes. Merchant-approved image replacement preserves the Shopify file ID and associations. In-place live replacements retain the original format. Download WebP or AVIF conversions as separate files. Responsive sizes and priority changes belong at the placement using the image. The app block provides this behavior for merchant-selected placements.

Eligible duplicate-theme CSS, JavaScript and Liquid files support narrowly scoped reviewed transformations. Font changes, script removal and third-party integrations receive review guidance. Coverage in a single page load cannot establish that code is unused across a store. Automatic fixture minification and lazy loading validate both viewports and a variant interaction before applying. Checkout has no write endpoint. Applying an image or restoring a backup verifies its current hash first. Host backups and the SQLite database on encrypted persistent storage.

## Tests

```sh
python -m unittest discover -s tests -v
```

The integration suite starts an isolated HTTP service and uses real Chromium. It checks merchant navigation, mobile navigation, twelve page/device tasks, image preview and approval, stale-preview rejection, restore, validated fixture optimizations and cross-origin request rejection. The browser workflow uses fast diagnostics for the complete catalog. A separate test runs real Lighthouse mobile and desktop measurements. Shopify credential rotation and error handling use mocked API responses.
