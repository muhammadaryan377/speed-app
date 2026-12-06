"use strict";
const pages = [
  "Overview",
  "Scanner",
  "Performance Issues",
  "Optimize Website",
  "Image Optimization",
  "Reports & Analytics",
  "History & Backups",
  "Scan Results",
  "Backup & Recovery",
];
const icons = [
  "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  "M3 8V3h5 M16 3h5v5 M21 16v5h-5 M8 21H3v-5 M3 12h18",
  "M12 3 2 21h20z M12 9v5 M12 17v1",
  "M3 7h18 M3 17h18 M8 4v6 M16 14v6",
  "M3 3h18v18H3z M3 18l6-7 4 5 3-3 5 6",
  "M3 3v18h18 M7 16v-4 M12 16V8 M17 16V5",
  "M3 11a9 9 0 1 1 2 7 M3 4v7h7 M12 7v6l4 2",
];
icons.push(icons[5], icons[6]);
const desc = [
  "Your storefront performance at a glance.",
  "Discover storefront pages and measure each device independently.",
  "Inspect the evidence behind each finding.",
  "Review available fixes and their approval requirements.",
  "Preview image changes and compare the savings.",
  "Compare repeated measurements of the same page and device.",
  "Review changes and restore an earlier asset version.",
  "Inspect completed measurements for each scan.",
  "Inspect saved theme changes and recover a duplicate.",
];
const $ = (s) => document.querySelector(s);
const esc = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const icon = (i) =>
  '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="' +
  icons[i] +
  '"/></svg>';
const slug = (i) =>
  [
    "overview",
    "scanner",
    "issues",
    "optimize",
    "images",
    "reports",
    "history",
    "results",
    "recovery",
  ][i];
const page = () =>
  Math.max(
    0,
    pages.findIndex((_, i) => "#" + slug(i) === location.hash),
  );
const kb = (n) =>
  n == null
    ? "—"
    : n >= 1e6
      ? (n / 1e6).toFixed(2) + " MB"
      : Math.round(n / 1000) + " kB";
const ms = (n) => (n == null ? "—" : Math.round(n) + " ms");
const sec = (n) => (n == null ? "—" : (n / 1000).toFixed(2) + " s");
const short = (u) => {
  try {
    return new URL(u).pathname.replace(/^\/fixture/, "") || "/";
  } catch {
    return u;
  }
};
const safeImage = (u) => {
  try {
    const x = new URL(u, location.origin);
    return x.protocol === "https:" || x.origin === location.origin
      ? esc(x.href)
      : "";
  } catch {
    return "";
  }
};
const btn = (text, action, cls = "", id = "") =>
  '<button class="' +
  cls +
  '" data-act="' +
  action +
  '" data-id="' +
  esc(id) +
  '">' +
  esc(text) +
  "</button>";
const pill = (s, cl = "") =>
  '<span class="pill ' + cl + '">' + esc(s) + "</span>";
const card = (name, value, hint) =>
  '<div class="card"><label>' +
  name +
  "</label><strong>" +
  value +
  "</strong><small>" +
  hint +
  "</small></div>";
const panel = (title, body, action = "") =>
  '<section class="panel"><div class="cardhead"><h2>' +
  title +
  "</h2>" +
  action +
  "</div>" +
  body +
  "</section>";
const empty = (t) => '<p class="empty">' + esc(t) + "</p>";
const table = (heads, rows) =>
  '<div class="tablewrap scroll"><table><thead><tr>' +
  heads.map((h) => "<th>" + h + "</th>").join("") +
  "</tr></thead><tbody>" +
  rows
    .map((r) => "<tr>" + r.map((c) => "<td>" + c + "</td>").join("") + "</tr>")
    .join("") +
  "</tbody></table></div>";
const select = (id, values, current) =>
  '<select aria-label="' +
  esc(id) +
  '" id="' +
  id +
  '">' +
  values
    .map(
      ([k, v]) =>
        '<option value="' +
        esc(k) +
        '" ' +
        (String(k) === String(current) ? "selected" : "") +
        ">" +
        esc(v) +
        "</option>",
    )
    .join("") +
  "</select>";
const policy = [
  ["Minify CSS / JavaScript", "Automatic after validation"],
  ["Resize images", "Merchant approval"],
  ["Compress images", "Merchant approval"],
  ["Lazy-load non-critical images", "Automatic after validation"],
  ["Remove unused CSS", "Preview and approval"],
  ["Remove JavaScript", "Manual approval"],
  ["Modify Liquid templates", "Preview and approval"],
  ["Disable third-party apps", "Manual approval"],
  ["Change fonts", "Preview and approval"],
  ["Modify checkout functionality", "No automatic changes"],
];
let state,
  device = "Mobile",
  group = "All categories",
  activeAsset = "",
  preview = null,
  settings = { width: 1200, quality: 80, format: "original" },
  reportHtml = "",
  reportToken = 0,
  cadenceDraft = null,
  issueQuery = "",
  toastTimer;
async function api(path, data) {
  const res = await fetch(
    "/api/" + path,
    data === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(data),
        },
  );
  const v = await res.json();
  if (!res.ok)
    throw Object.assign(Error(v.error || "Request failed"), {
      status: res.status,
    });
  return v;
}
function toast(t) {
  $("#toast").textContent = t;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($("#toast").textContent = ""), 6000);
}
function modal(html) {
  $("#dialog-content").innerHTML = html;
  const heading = $("#dialog-content h2");
  if (heading) {
    heading.id = "dialog-title";
    heading.tabIndex = -1;
  }
  if (!$("#modal").open) $("#modal").showModal();
  heading?.focus();
}
function goto(i) {
  location.hash = slug(i);
  setMenu(false);
}
function active() {
  return ["running", "queued"].includes(state.scans[0]?.status);
}
function metric(key) {
  const a = state.tasks
    .filter((t) => t.device === device && Number.isFinite(t.metrics[key]))
    .map((t) => t.metrics[key])
    .sort((a, b) => a - b);
  return a.length
    ? (a[Math.floor((a.length - 1) / 2)] + a[Math.floor(a.length / 2)]) / 2
    : null;
}
function overview() {
  const s = state.scans[0],
    done = s?.done || 0,
    count = state.findings.length;
  const coverage = s?.total ? Math.round((100 * done) / s.total) : 0;
  const status = active()
    ? "Scanning storefront"
    : s
      ? {
          complete: "Scan complete",
          partial: "Scan partially complete",
          failed: "Scan needs attention",
        }[s.status] || s.status
      : "Establish your baseline";
  const hero = `<section class="hero"><div class="hero-copy"><span class="eyebrow">Scan coverage</span><h2>${esc(status)}</h2><p>${s ? done + " of " + s.total + " page and device checks completed successfully." : "Measure how your pages load on mobile and desktop."}</p>${s ? btn("View scan details", "scanner", "hero-link") : ""}</div><div class="coverage-ring" style="--coverage:${coverage}%"><div><strong>${s ? coverage + "%" : "—"}</strong><small>Coverage</small></div></div></section>`;
  const measured = state.tasks
    .filter((t) => t.device === device && Number.isFinite(t.metrics.lcp))
    .sort((a, b) => b.metrics.lcp - a.metrics.lcp)
    .slice(0, 5);
  const chart = measured.length
    ? panel(
        "Loading time by page",
        measured
          .map(
            (t) =>
              '<div class="timing"><span>' +
              esc(short(t.url)) +
              '</span><div class="track"><i style="width:' +
              Math.round(
                (t.metrics.lcp * 100) / Math.max(1, measured[0].metrics.lcp),
              ) +
              '%"></i></div><strong>' +
              sec(t.metrics.lcp) +
              "</strong></div>",
          )
          .join(""),
        pill(device + " · LCP"),
      )
    : "";
  return (
    hero +
    '<div class="cardhead" style="margin:22px 0 0"><h2>Lab measurements</h2>' +
    select(
      "device",
      [
        ["Mobile", "Mobile"],
        ["Desktop", "Desktop"],
      ],
      device,
    ) +
    '</div><div class="cards">' +
    card(
      "Largest contentful paint",
      sec(metric("lcp")),
      "Median across measured pages",
    ) +
    card(
      "Layout shift",
      metric("cls")?.toFixed(3) ?? "—",
      "Median across measured pages",
    ) +
    card(
      "Transferred per page",
      kb(metric("bytes")),
      "Median network transfer",
    ) +
    "</div>" +
    '<div class="overview-grid">' +
    chart +
    panel(
      "Priority findings",
      issueTable(
        state.findings
          .filter((f) => f.device === device)
          .sort(
            (a, b) => Number(b.level === "High") - Number(a.level === "High"),
          )
          .slice(0, 4),
      ),
      btn("View all " + count, "issues", "link"),
    ) +
    "</div>" +
    panel(
      "Real-user Core Web Vitals",
      '<p class="muted">Field data requires eligible traffic. See Reports &amp; Analytics for available Chrome UX Report measurements.</p>',
      btn("Open reports", "reports", "link"),
    )
  );
}
function issueTable(list) {
  return list.length
    ? table(
        ["Finding", "Resource", "Device", "Priority", ""],
        list.map((f) => [
          esc(f.title),
          esc(short(f.resource)),
          esc(f.device),
          pill(f.level, f.level === "High" ? "high" : ""),
          btn("Inspect", "inspect", "", state.findings.indexOf(f)),
        ]),
      )
    : empty(
        active()
          ? "Findings will appear as pages finish."
          : "No findings in this view.",
      );
}
function scanSchedule() {
  return panel(
    "Scheduled scans",
    '<div class="actions">' +
      select(
        "cadence",
        [
          [0, "Off"],
          [24, "Daily"],
          [168, "Weekly"],
        ],
        cadenceDraft ?? state.schedule.hours,
      ) +
      btn("Save schedule", "schedule") +
      "</div>" +
      (state.schedule.hours
        ? '<p class="muted">Next scan due ' +
          esc(new Date(state.schedule.next_at * 1000).toLocaleString()) +
          "</p>"
        : ""),
  );
}
function coverageSummary() {
  const scan = state.scans[0];
  if (!scan) return "";
  const skipped = state.skips.reduce((n, s) => n + s.pages, 0);
  const devices = ["Mobile", "Desktop"].map((d) => {
    const rows = state.tasks.filter((t) => t.device === d);
    const count = (status) => rows.filter((t) => t.status === status).length;
    return [
      d,
      scan.tracked ? rows.length + skipped : rows.length + "+",
      count("complete"),
      scan.tracked ? skipped : "Unknown",
      count("failed"),
      rows.length - count("complete") - count("failed"),
    ];
  });
  const failures = state.tasks.filter((t) => t.status === "failed");
  const canRetry = ["failed", "partial"].includes(scan.status);
  return panel(
    "Coverage by device · scan #" + scan.id,
    table(
      [
        "Device",
        "Discovered",
        "Tested successfully",
        "Skipped",
        "Failed",
        "Pending",
      ],
      devices,
    ) +
      (state.skips.length
        ? "<p>" +
          state.skips.map((s) => esc(s.reason) + " · " + s.pages).join(" / ") +
          "</p>"
        : "") +
      (!scan.tracked
        ? "<p>Skipped pages were not recorded for this scan.</p>"
        : "") +
      (scan.error ? "<p>" + esc(scan.error) + "</p>" : "") +
      (failures.length
        ? table(
            ["Failed page", "Device", "Reason", ""],
            failures.map((t) => [
              esc(short(t.url)),
              esc(t.device),
              esc(t.error || "No reason recorded"),
              canRetry
                ? btn("Retry this check", "retry-page", "", t.id)
                : "Queued scan active",
            ]),
          )
        : ""),
    canRetry && failures.length ? btn("Retry failed checks", "retry") : "",
  );
}
function scannerView() {
  const s = state.scans[0];
  return (
    panel(
      "Scan coverage",
      s
        ? '<div class="cardhead"><span>Scan #' +
            s.id +
            " · " +
            esc(s.started) +
            " UTC</span>" +
            pill(s.status) +
            "</div><p>" +
            s.done +
            " completed · " +
            s.failed +
            " failed · " +
            (s.total - s.done - s.failed) +
            ' pending</p><span class="bar"><i style="width:' +
            ((s.done + s.failed) * 100) / (s.total || 1) +
            '%"></i></span>' +
            (s.error ? '<p class="error">' + esc(s.error) + "</p>" : "")
        : empty("Start a scan to discover your storefront."),
    ) +
    panel(
      "Storefront scope",
      '<div class="actions"><label>URL path prefix <input id="scan-prefix" value="' +
        esc(state.scope) +
        '"></label>' +
        btn("Save scope", "scope") +
        "</div><small>Applies to new scans. Use / for all discoverable storefront pages.</small>",
    ) +
    coverageSummary() +
    scanSchedule() +
    panel(
      "Page queue",
      table(
        [
          "Page",
          "Type",
          "Device",
          "State",
          "LCP",
          "Requests",
          "Profile",
          "Capture",
        ],
        state.tasks.map((t) => [
          esc(short(t.url)),
          esc(t.type),
          esc(t.device),
          pill(t.status) + (t.error ? "<p>" + esc(t.error) + "</p>" : ""),
          sec(t.metrics.lcp),
          t.metrics.requests ?? "—",
          esc(t.profile),
          t.status === "complete" ? btn("View", "capture", "", t.id) : "—",
        ]),
      ),
    )
  );
}
function filteredIssues() {
  const needle = issueQuery.trim().toLowerCase();
  const matches = state.recommendations.filter(
    (f) =>
      (group === "All categories" || f.group === group) &&
      [f.title, f.resource, ...f.pages, ...f.devices, f.level].some((value) =>
        value.toLowerCase().includes(needle),
      ),
  );
  const rows = matches.map((f) => [
    esc(f.title),
    esc(short(f.resource)),
    f.pages.length,
    esc(f.devices.join(", ")),
    pill(f.level),
    btn("Inspect", "decision", "", state.recommendations.indexOf(f)),
  ]);
  return (
    '<p class="result-count" role="status">' +
    matches.length +
    " matching findings</p>" +
    (rows.length
      ? table(["Finding", "Resource", "Pages", "Devices", "Priority", ""], rows)
      : empty("No matching findings."))
  );
}
function issues() {
  const groups = [
    "All categories",
    ...new Set(state.findings.map((f) => f.group)),
  ];
  return panel(
    "Detected issues",
    '<div class="filters"><input type="search" id="issue-search" aria-label="Search findings" placeholder="Search findings or page URLs" value="' +
      esc(issueQuery) +
      '">' +
      select(
        "group",
        groups.map((g) => [g, g]),
        group,
      ) +
      '</div><div id="issue-results">' +
      filteredIssues() +
      "</div>",
  );
}
function optimize() {
  return (
    workspaces() +
    panel(
      "Available transformations",
      table(
        ["Theme asset", "Reviewed change"],
        [
          [
            "CSS",
            "Remove formatting whitespace while preserving selectors, declarations and comments.",
          ],
          [
            "JavaScript",
            "Reprint parsed source while retaining names, comments and execution order.",
          ],
          [
            "Liquid layouts",
            "Remove adjacent identical static preconnect or DNS-prefetch hints in the document head.",
          ],
        ],
      ),
    ) +
    panel("Approval policy", table(["Change", "Required approval"], policy))
  );
}
function images() {
  return (
    panel(
      "Image library",
      state.assets.length
        ? '<div class="filters"><input id="asset-filter" type="search" aria-label="Filter image library" placeholder="Filter by name" value="' +
            esc(imageSearch) +
            '"><span id="batch-count">' +
            selectedImages.size +
            " selected</span>" +
            btn("Preview selected", "batch-settings") +
            '</div><div class="gallery">' +
            state.assets
              .map(
                (a) =>
                  '<article class="asset" data-name="' +
                  esc(a.name) +
                  '" ' +
                  (a.name.toLowerCase().includes(imageSearch) ? "" : "hidden") +
                  '><img loading="lazy" src="' +
                  safeImage(a.url) +
                  '" alt="' +
                  esc(a.name) +
                  '"><div><h3>' +
                  esc(a.name) +
                  '</h3><label><input name="batch-image" type="checkbox" value="' +
                  esc(a.id) +
                  '" ' +
                  (selectedImages.has(a.id) ? "checked" : "") +
                  "> Select</label>" +
                  btn("Optimize image", "image", "", a.id) +
                  "</div></article>",
              )
              .join("") +
            "</div>"
        : empty("Sync your Shopify files to load images."),
      btn("Refresh library", "sync"),
    ) + batchPanel()
  );
}
function history() {
  return (
    panel(
      "Change history",
      state.history.length
        ? table(
            ["Asset", "Changed (UTC)", "State", "Size change", "Action"],
            state.history.map((c) => [
              esc(c.name),
              esc(c.created),
              pill(c.status),
              c.kind === "image"
                ? kb(c.oldBytes) + " → " + kb(c.newBytes)
                : "Theme update",
              c.status === "applied"
                ? btn("Restore", "askrestore", "", c.id)
                : "—",
            ]),
          )
        : empty("Applied changes and their backups will appear here."),
      btn("Check status", "reconcile"),
    ) + workspaces(true)
  );
}
function reports() {
  const runs = state.scans
    .filter((s) => s.done)
    .map((s) => [s.id, "#" + s.id + " · " + s.started]);
  return (
    coverageSummary() +
    panel(
      "Approved theme change results",
      state.workspaces.length
        ? table(
            ["Theme", "State", ""],
            state.workspaces.map((w) => [
              esc(w.name),
              pill(w.state),
              btn("View change results", "theme-open", "", w.id),
            ]),
          )
        : empty("Validate an approved change to compare both theme previews."),
    ) +
    panel(
      "Compare lab scans",
      runs.length > 1
        ? '<div class="filters"><label>Baseline ' +
            select("baseline", runs, runs[1]?.[0] ?? runs[0][0]) +
            "</label><label>Comparison " +
            select("comparison", runs, runs[0][0]) +
            "</label>" +
            btn("Compare", "compare") +
            '</div><div id="comparison-result">' +
            (reportHtml ||
              empty(
                "Choose two scans to compare matching pages and devices.",
              )) +
            "</div>"
        : empty(
            runs.length
              ? "Complete a second scan to compare performance changes."
              : "Complete two scans to compare performance changes.",
          ) + btn("Open scanner", "scanner"),
    ) +
    panel(
      "Real-user measurements",
      '<p class="muted">75th percentile targets · LCP ≤ 2.5 s · INP ≤ 200 ms · CLS ≤ 0.1. Field data is reported separately for each device.</p><div class="actions">' +
        btn("Look up field data", "field") +
        '</div><div id="field-result"></div>',
    )
  );
}
function render() {
  if (!state) return;
  const i = page();
  $("#nav").innerHTML = pages
    .map(
      (n, j) =>
        '<a href="#' +
        slug(j) +
        '" ' +
        (j === i ? 'class="active" aria-current="page"' : "") +
        ">" +
        icon(j) +
        esc(n) +
        "</a>",
    )
    .join("");
  if (i !== 5) reportHtml = "";
  document.title = pages[i] + " · Speed App";
  $("#crumb").textContent = pages[i];
  $("#storelabel").textContent =
    state.shop === "demo" ? "Fieldwork · test store" : state.shop;
  const action =
    i <= 1 && !(i === 1 && active())
      ? btn(
          active() ? "View scan progress" : "Run storefront scan",
          active() ? "scanner" : "scan",
          "primary",
        )
      : "";
  $("#main").innerHTML =
    '<div class="heading"><div><h1>' +
    pages[i] +
    '</h1><p class="sub">' +
    desc[i] +
    "</p></div>" +
    action +
    "</div>" +
    [
      overview,
      scannerView,
      issues,
      optimize,
      images,
      reports,
      history,
      scanResults,
      () => workspaces(true),
    ][i]();
}
async function refresh() {
  state = await api("state");
  render();
}
async function run(action, id, el) {
  if (action === "decision") {
    const f = state.recommendations[Number(id)];
    modal(
      "<h2>" +
        esc(f.title) +
        "</h2><p>" +
        esc(f.evidence) +
        "</p><code>" +
        esc(f.resource) +
        "</code>" +
        table(
          ["Decision", "Assessment"],
          [
            "confidence",
            "risk",
            "eligibility",
            "impact",
            "cost",
            "dependencies",
            "validation",
          ].map((k) => [esc(k), esc(f[k])]),
        ) +
        "<details><summary>Affected pages (" +
        f.pages.length +
        ")</summary>" +
        f.pages.map((p) => "<p><code>" + esc(p) + "</code></p>").join("") +
        "</details>",
    );
    return;
  }
  if (action.startsWith("batch-")) return batchAction(action, id);
  if (action.startsWith("theme-")) return themeAction(action, id);
  if (action === "retry-page" || action === "retry") {
    await api("retry", {
      scan: state.scans[0].id,
      task: action === "retry-page" ? Number(id) : null,
    });
    await refresh();
    toast("Failed checks queued for retry.");
    return;
  }
  if (action === "run-results") {
    const rows = await api("report?id=" + encodeURIComponent(id));
    modal(
      "<h2>Scan #" +
        Number(id) +
        "</h2>" +
        (rows.length
          ? table(
              ["Page", "Device", "LCP", "Transfer"],
              rows.map((r) => [
                esc(short(r.url)),
                esc(r.device),
                sec(r.metrics.lcp),
                kb(r.metrics.bytes),
              ]),
            )
          : empty("No completed measurements.")),
    );
    return;
  }
  if (action === "scope") {
    await api("scope", { prefix: $("#scan-prefix").value });
    await refresh();
    toast("Scope saved for new scans.");
    return;
  }
  if (action === "schedule") {
    await api("schedule", { hours: Number($("#cadence").value) });
    await refresh();
    cadenceDraft = null;
    toast("Scan schedule saved.");
    return;
  }
  if (["issues", "reports", "images", "scanner"].includes(action)) {
    goto({ issues: 2, reports: 5, images: 4, scanner: 1 }[action]);
    return;
  }
  if (action === "scan") {
    await api("scan", {});
    goto(1);
    await refresh();
    return;
  }
  if (action === "inspect") {
    const f = state.findings[id];
    const asset =
      state.assets.find((a) => short(a.url) === short(f.resource)) ||
      state.assets.find((a) => short(f.resource).endsWith("/" + a.name));
    const fix =
      asset && f.group === "Images"
        ? btn("Preview image change", "image", "primary", asset.id)
        : state.shop === "demo"
          ? ""
          : '<a target="_blank" rel="noopener" href="https://' +
            esc(state.shop) +
            '/admin/themes/current/editor">Open theme editor</a>';
    modal(
      "<h2>" +
        esc(f.title) +
        "</h2><p>" +
        esc(f.evidence) +
        '</p><p class="notice">' +
        esc(f.action) +
        "</p><p>Resource<br><code>" +
        esc(f.resource) +
        "</code></p><p>Page<br><code>" +
        esc(f.page) +
        "</code></p><p>" +
        esc(f.device) +
        " · " +
        esc(f.group) +
        "</p>" +
        fix,
    );
    return;
  }
  if (action === "capture") {
    modal(
      '<h2>Scan viewport</h2><img style="width:100%;height:auto" alt="Captured storefront viewport" src="/api/capture?id=' +
        Number(id) +
        '">',
    );
    return;
  }
  if (action === "image" || action === "adjust") {
    if (action === "image") {
      activeAsset = id;
      settings = { width: 1200, quality: 80, format: "original" };
    }
    const a = state.assets.find((a) => a.id === activeAsset);
    modal(
      "<h2>" +
        esc(a.name) +
        '</h2><div class="form"><label>Maximum width (px)<input type="number" id="width" min="1" max="16000" value="' +
        esc(settings.width) +
        '"></label><label>Quality (1–100)<input type="number" id="quality" min="1" max="100" value="' +
        esc(settings.quality) +
        '"></label><label>Format ' +
        select(
          "format",
          ["original", "webp", "avif", "png", "jpeg"].map((v) => [v, v]),
          settings.format,
        ) +
        "</label>" +
        btn("Generate preview", "preview", "primary") +
        "</div>",
    );
    return;
  }
  if (action === "preview") {
    for (const field of [$("#width"), $("#quality")]) {
      field.required = true;
      if (!field.reportValidity()) return;
    }
    settings = {
      width: $("#width").value,
      quality: $("#quality").value,
      format: $("#format").value,
    };
    const result = await api("preview", { asset: activeAsset, ...settings });
    if (!el.isConnected || !$("#modal").open) return;
    preview = result;
    const r = preview;
    modal(
      '<h2>Review image change</h2><div class="comparison">' +
        ["before", "after"]
          .map(
            (k, i) =>
              '<div><img alt="' +
              k +
              '" src="' +
              r[k] +
              '"><b>' +
              k +
              "</b><p>" +
              kb(i ? r.newBytes : r.oldBytes) +
              " · " +
              (i ? r.newSize : r.oldSize).join(" × ") +
              "</p></div>",
          )
          .join("") +
        '</div><p class="notice">Saves ' +
        kb(r.oldBytes - r.newBytes) +
        ". This replaces the shared asset wherever it is used. Check zoom and transparency.</p>" +
        (r.canApply
          ? btn("Approve & apply", "apply", "primary", r.id)
          : "<p>Download this format as a separate asset. In-place replacement preserves the original file format.</p>") +
        btn("Adjust settings", "adjust") +
        ' <a class="download" href="/api/export-image?id=' +
        r.id +
        '">Download optimized image</a>',
    );
    return;
  }
  if (action === "askrestore") {
    const asset = state.history.find((c) => String(c.id) === id);
    modal(
      "<h2>Restore original version?</h2><p><strong>" +
        esc(asset?.name) +
        "</strong> will return to its backed-up version. If the asset has changed since optimization, restore will stop.</p>" +
        btn("Restore original", "restore", "primary", id),
    );
    return;
  }
  if (action === "compare") {
    if ($("#baseline").value === $("#comparison").value)
      throw Error("Choose two different scans to compare.");
    const token = ++reportToken;
    const [a, b] = await Promise.all([
      api("report?id=" + $("#baseline").value),
      api("report?id=" + $("#comparison").value),
    ]);
    if (!el.isConnected || token !== reportToken) return;
    const keys = new Map(
      a.map((r) => [r.url + "|" + r.device + "|" + r.profile, r.metrics]),
    );
    reportHtml =
      table(
        [
          "Page / device",
          "LCP",
          "CLS",
          "Transfer",
          "FCP",
          "TTFB",
          "TBT",
          "JS CPU",
          "CSS²",
          "Requests",
        ],
        b
          .filter((r) => keys.has(r.url + "|" + r.device + "|" + r.profile))
          .map((r) => {
            const old = keys.get(r.url + "|" + r.device + "|" + r.profile);
            return [
              esc(short(r.url)) + " · " + r.device,
              ...[
                ["lcp", sec],
                ["cls", (x) => x?.toFixed(3) ?? "—"],
                ["bytes", kb],
                ["fcp", sec],
                ["ttfb", ms],
                ["tbt", ms],
                ["js", ms],
                ["cssBlocking", ms],
                ["requests", (x) => x ?? "—"],
              ].map(
                ([key, fmt]) => fmt(old[key]) + " → " + fmt(r.metrics[key]),
              ),
            ];
          }),
      ) +
      "<small>TBT uses Lighthouse. ² Summed blocking stylesheet request durations; requests may overlap.</small>";
    const matched = b.filter((r) =>
      keys.has(r.url + "|" + r.device + "|" + r.profile),
    );
    const ranges = matched
      .filter((r) => r.samples.length > 1)
      .map((r) => {
        const ns = r.samples.map((v) => v.lcp).filter(Number.isFinite);
        return [
          esc(short(r.url)),
          esc(r.device),
          ns.length,
          ns.length ? sec(Math.min(...ns)) + " – " + sec(Math.max(...ns)) : "—",
        ];
      });
    if (ranges.length)
      reportHtml += panel(
        "Comparison run variation",
        table(["Page", "Device", "Runs", "LCP range"], ranges),
      );
    if (!matched.length)
      reportHtml = empty(
        "No matching pages, devices and measurement profiles in these scans.",
      );
    reportHtml += "<p>" + btn("Export comparison", "exportreport") + "</p>";
    window.currentComparison = { baseline: a, comparison: b };
    $("#comparison-result").innerHTML = reportHtml;
    return;
  }
  if (action === "exportreport") {
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(window.currentComparison, null, 2)], {
        type: "application/json",
      }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = "speed-app-comparison.json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    return;
  }
  if (action === "field") {
    const r = await api("field");
    if (!el.isConnected) return;
    $("#field-result").innerHTML = r.message
      ? empty(r.message)
      : '<p class="notice">Origin: ' +
        esc(r.origin) +
        "</p>" +
        table(
          ["Device", "LCP", "INP", "CLS", "Window"],
          r.rows.map((x) => [
            esc(x.device),
            ms(x.lcp),
            ms(x.inp),
            esc(x.cls ?? "—"),
            esc(
              [x.period?.firstDate, x.period?.lastDate]
                .filter(Boolean)
                .map((d) => [d.year, d.month, d.day].join("-"))
                .join(" to "),
            ),
          ]),
        );
    return;
  }
  if (
    ["apply", "restore", "auto", "retry", "sync", "reconcile"].includes(action)
  ) {
    await api(action, action === "auto" ? { asset: id } : { id: Number(id) });
    if (el.isConnected && el.closest("dialog")) $("#modal").close();
    await refresh();
    const record = state.history.find((change) => String(change.id) === id);
    const messages = {
      auto: "Validation passed. Change applied.",
      apply:
        record?.status === "applied"
          ? "Image change applied. The original is saved in History & Backups."
          : "Change submitted. Check its status in History & Backups.",
      restore:
        record?.status === "restored"
          ? "Original version restored."
          : "Restore submitted. Check its status in History & Backups.",
      retry: "Failed checks queued for retry.",
      sync: "Image library refreshed.",
      reconcile: "Change statuses refreshed.",
    };
    toast(messages[action]);
  }
}
document.addEventListener("click", async (e) => {
  const el = e.target.closest("[data-act]");
  if (!el) return;
  const label = el.textContent;
  const pending = {
    preview: "Generating preview…",
    apply: "Applying change…",
    restore: "Restoring…",
    auto: "Validating…",
    scan: "Queuing scan…",
    sync: "Refreshing images…",
    retry: "Queuing checks…",
    reconcile: "Checking status…",
    field: "Looking up data…",
    compare: "Comparing…",
    schedule: "Saving…",
  };
  el.disabled = true;
  if (pending[el.dataset.act]) {
    el.textContent = pending[el.dataset.act];
    el.setAttribute("aria-busy", "true");
  }
  try {
    await run(el.dataset.act, el.dataset.id, el);
  } catch (err) {
    if ($("#modal").open) {
      let p = $("#dialog-content .error");
      if (!p) {
        p = document.createElement("p");
        p.className = "error";
        p.setAttribute("role", "alert");
        $("#dialog-content").append(p);
      }
      p.textContent = err.message;
    } else toast(err.message);
  } finally {
    el.disabled = false;
    el.textContent = label;
    el.removeAttribute("aria-busy");
  }
});
document.addEventListener("change", (e) => {
  if (e.target.id === "cadence") cadenceDraft = e.target.value;
  if (e.target.id === "device") {
    device = e.target.value;
    render();
  }
  if (["comparison", "baseline"].includes(e.target.id)) {
    ++reportToken;
    reportHtml = "";
    $("#comparison-result").textContent =
      "Select Compare to update these results.";
  }
  if (e.target.id === "group") {
    group = e.target.value;
    $("#issue-results").innerHTML = filteredIssues();
  }
});
$("#close").onclick = () => $("#modal").close();
function setMenu(open) {
  document.body.classList.toggle("open", open);
  $("#menu").setAttribute("aria-expanded", String(open));
  $("#scrim").hidden = !open;
  $("#main").inert = open;
}
matchMedia("(max-width:700px)").addEventListener("change", (e) => {
  if (!e.matches) setMenu(false);
});
$("#menu").onclick = () => setMenu(!document.body.classList.contains("open"));
$("#scrim").onclick = () => {
  setMenu(false);
  $("#menu").focus();
};
function jumpList(query) {
  const matches = pages
    .map((name, i) => ({ name, i }))
    .filter(({ name }) =>
      name.toLowerCase().includes(query.trim().toLowerCase()),
    );
  $("#jump-results").innerHTML =
    matches
      .map(
        ({ name, i }) =>
          '<button type="button" data-page="' +
          i +
          '">' +
          icon(i) +
          esc(name) +
          "</button>",
      )
      .join("") || empty("No matching screens.");
}
function openJump() {
  if (!state) return;
  setMenu(false);
  modal(
    '<h2>Jump to a screen</h2><input id="jump-query" aria-label="Find a screen" placeholder="Find a screen…" autocomplete="off"><div id="jump-results"></div>',
  );
  jumpList("");
  $("#jump-query").focus();
}
$("#jump").onclick = openJump;
document.addEventListener("input", (e) => {
  if (e.target.id === "jump-query") jumpList(e.target.value);
  if (e.target.id === "issue-search") {
    issueQuery = e.target.value;
    $("#issue-results").innerHTML = filteredIssues();
  }
});
document.addEventListener("click", (e) => {
  const target = e.target.closest("[data-page]");
  if (target) {
    $("#modal").close();
    goto(Number(target.dataset.page));
  }
});
document.addEventListener("keydown", (e) => {
  if (
    (e.ctrlKey || e.metaKey) &&
    e.key.toLowerCase() === "k" &&
    !$("#modal").open
  ) {
    e.preventDefault();
    openJump();
  }
  if (e.key === "Enter" && e.target.id === "jump-query")
    $("#jump-results button")?.click();
  if (e.key === "Escape" && document.body.classList.contains("open")) {
    setMenu(false);
    $("#menu").focus();
  }
});
$("#nav").addEventListener("click", () => setMenu(false));
window.addEventListener("hashchange", () => {
  setMenu(false);
  render();
  $("#main").focus({ preventScroll: true });
  window.scrollTo(0, 0);
});
$(".skip").onclick = (e) => {
  e.preventDefault();
  $("#main").focus();
};
refresh().catch((err) => {
  $("#jump").disabled = true;
  if (err.status !== 403) {
    $("#main").innerHTML =
      '<h1>Workspace unavailable</h1><p class="sub">' +
      esc(err.message) +
      '</p><button id="reload" class="primary">Try again</button>';
    $("#reload").onclick = () => location.reload();
    return;
  }

  $("#main").innerHTML =
    '<h1>Connect your store</h1><p class="sub">' +
    esc(err.message) +
    '</p><form class="panel form" action="/install"><label>Shopify store domain<input required name="shop" placeholder="your-store.myshopify.com"></label><button class="primary">Connect Shopify</button></form>';
});
setInterval(() => {
  if (
    state &&
    active() &&
    !$("#modal").open &&
    !document.activeElement?.matches("select,input,button:focus-visible") &&
    [0, 1, 2].includes(page())
  )
    refresh().catch((e) => toast(e.message));
}, 2500);
