"use strict";
let workspace;
let duplicationKey;
function workspaces(recovery = false) {
  const rows = state.workspaces.map((r) => [
    esc(r.name),
    pill(r.state),
    btn(
      recovery ? "Inspect recovery" : "Open workspace",
      "theme-open",
      "",
      r.id,
    ),
  ]);
  return panel(
    recovery ? "Theme backups and audit trails" : "Theme workspaces",
    rows.length
      ? table(["Duplicate", "State", ""], rows)
      : empty("Create a duplicate to prepare a reversible theme change."),
    recovery
      ? ""
      : state.themeAccess
        ? btn("Select a theme", "theme-select", "primary")
        : pill("Theme access unavailable"),
  );
}
function showWorkspace(w) {
  workspace = w;
  const buttons = [];
  if (["draft", "preview"].includes(w.state))
    buttons.push(btn("Choose theme files", "theme-choose"));
  if (["preview", "applying"].includes(w.state))
    buttons.push(
      btn(
        w.state === "preview"
          ? "Approve exact changes"
          : "Resume approved batch",
        "theme-apply",
        "primary",
      ),
    );
  if (["applied", "validation_failed", "validated"].includes(w.state))
    buttons.push(
      btn("Test both storefront previews", "theme-validate", "primary"),
    );
  if (
    [
      "applied",
      "applying",
      "validation_failed",
      "validated",
      "restoring",
    ].includes(w.state)
  )
    buttons.push(btn("Review rollback", "theme-undo"));
  if (["validated", "publishing"].includes(w.state) && state.shop !== "demo")
    buttons.push(btn("Review publication", "theme-confirm"));
  if (w.state === "duplicating")
    buttons.push(btn("Check duplication status", "theme-recover"));
  if (w.state === "validating")
    buttons.push(btn("Refresh progress", "theme-open", "", w.id));
  if (["applying", "restoring"].includes(w.state))
    buttons.unshift(btn("Check change status", "theme-check", "primary"));
  const progress = w.coverage.total
    ? "<p>" +
      w.coverage.done +
      " / " +
      w.coverage.total +
      " preview measurements completed · " +
      w.coverage.failed +
      " failed</p>"
    : "";
  if (["published", "reverting"].includes(w.state) && w.previous)
    buttons.push(btn("Review switch back", "theme-confirm-revert"));
  const previews = w.target
    ? '<a target="_blank" rel="noopener" href="' +
      (state.shop === "demo"
        ? "/fixture/"
        : "https://" + esc(state.shop) + "/") +
      "?preview_theme_id=" +
      encodeURIComponent(w.target.split("/").pop()) +
      '">Open duplicate preview</a>'
    : "";
  const diffs = w.files
    .map(
      (f) =>
        "<details><summary>" +
        esc(f.name) +
        " · " +
        f.saved +
        " source bytes saved · " +
        esc(f.state) +
        "</summary><p>" +
        esc(w.observations?.[f.name] || "") +
        "</p><pre>" +
        esc(f.diff) +
        "</pre></details>",
    )
    .join("");
  const metrics = w.evidence
    ? table(
        ["Path", "Theme", "Device", "Lab LCP", "CLS", "Transfer", "Error"],
        w.evidence.map((e) => [
          esc(e.path),
          esc(e.theme),
          esc(e.device),
          sec(e.metrics.lcp),
          esc(e.metrics.cls),
          kb(e.metrics.bytes),
          esc(e.error),
        ]),
      )
    : "";
  modal(
    "<h2>" +
      esc(w.name) +
      "</h2>" +
      pill(w.state) +
      " " +
      previews +
      progress +
      (w.observations
        ? table(
            ["File", "Current change status"],
            Object.entries(w.observations).map(([name, status]) => [
              esc(name),
              esc(status),
            ]),
          )
        : "") +
      (w.files.length
        ? table(
            [
              "Approved file preview",
              "Original size",
              "Optimized size",
              "Source savings",
            ],
            w.files.map((f) => [
              esc(f.name),
              f.originalBytes.toLocaleString() + " B",
              f.approvedBytes.toLocaleString() + " B",
              f.saved.toLocaleString() + " B",
            ]),
          )
        : "") +
      themeVerdicts(w) +
      diffs +
      metrics +
      '<div class="actions">' +
      buttons.join("") +
      "</div><details><summary>Audit trail</summary>" +
      table(
        ["UTC", "Event", "File"],
        w.events.map((e) => [esc(e.created), esc(e.action), esc(e.detail)]),
      ) +
      "</details>",
  );
}
function themeVerdicts(w) {
  if (!w.verdicts?.length) return "";
  const labels = { lcp: "LCP", cls: "CLS", bytes: "Transfer" };
  function value(n, metric) {
    if (n == null) return "—";
    return metric === "bytes"
      ? n.toLocaleString() + " B"
      : metric === "lcp"
        ? sec(n)
        : n.toFixed(3);
  }
  return (
    "<h3>Before and after</h3><p>" +
    (w.files.length === 1
      ? esc(w.files[0].name)
      : "Combined effect of the approved files. Individual contributions were not measured.") +
    " · Lab medians by page and device. Each theme was sampled three times for new validations. Directional verdicts require non-overlapping ranges with a gap above 100 ms for LCP, 0.01 for CLS, or zero bytes for transfer.</p>" +
    ["Mobile", "Desktop"]
      .map(
        (device) =>
          "<h4>" +
          device +
          "</h4>" +
          table(
            ["Page", "Metric", "Original", "Optimized", "Verdict"],
            w.verdicts
              .filter((r) => r.device === device)
              .map((r) => [
                esc(r.path),
                labels[r.metric],
                value(r.before, r.metric),
                value(r.after, r.metric),
                esc(r.verdict),
              ]),
          ),
      )
      .join("")
  );
}
async function themeAction(action, id) {
  if (action === "theme-select") {
    const list = await api("themes");
    if (!list.length) {
      modal("<h2>Select a theme</h2>" + empty("No accessible themes."));
      return;
    }
    duplicationKey = crypto.randomUUID();
    modal(
      "<h2>Select a theme</h2><label>Original theme " +
        select(
          "source-theme",
          list.map((t) => [t.id, t.name + " · " + t.role]),
          list[0].id,
        ) +
        "</label><p>Changes will be saved to a new unpublished duplicate.</p>" +
        btn("Create unpublished duplicate", "theme-duplicate", "primary"),
    );
    return;
  }
  if (action === "theme-open") {
    showWorkspace(await api("theme/workspace?run=" + encodeURIComponent(id)));
    return;
  }
  if (action === "theme-choose") {
    const names = await api(
      "theme/assets?run=" + encodeURIComponent(workspace.id),
    );
    modal(
      '<h2>Select assets to optimize</h2><p>Preview CSS and JavaScript formatting or duplicate static connection hints in Liquid layouts. Select up to twelve files.</p><div class="file-list">' +
        names
          .map(
            (n) =>
              '<label><input type="checkbox" name="theme-file" value="' +
              esc(n) +
              '"> ' +
              esc(n) +
              "</label>",
          )
          .join("") +
        "</div>" +
        btn("Generate exact preview", "theme-plan", "primary"),
    );
    return;
  }
  if (action === "theme-undo") {
    modal(
      "<h2>Restore the duplicate?</h2><p>Restore the saved source for the approved files in " +
        esc(workspace.name) +
        ". Conflicting edits stop the operation.</p>" +
        btn("Restore approved batch", "theme-restore", "primary"),
    );
    return;
  }
  if (action === "theme-confirm-revert") {
    modal(
      "<h2>Switch back to the previous live theme?</h2><p>Type <strong>" +
        esc(workspace.previous.name) +
        '</strong> to approve restoring that theme as live.</p><input id="publish-name" aria-label="Previous theme name">' +
        btn("Switch back to previous theme", "theme-revert", "primary"),
    );
    return;
  }
  if (action === "theme-confirm") {
    modal(
      "<h2>Publish this theme?</h2><p>This replaces the current live theme. Review the storefront and type <strong>" +
        esc(workspace.name) +
        '</strong> to approve.</p><input id="publish-name" aria-label="Duplicate theme name">' +
        btn("Publish duplicate", "theme-publish", "primary"),
    );
    return;
  }
  const op = action.slice(6);
  const data =
    op === "duplicate"
      ? { source: $("#source-theme").value, key: duplicationKey }
      : op === "recover"
        ? { source: workspace.source, key: workspace.id }
        : { run: workspace.id, approval: workspace.approval };
  if (op === "plan")
    data.files = [
      ...document.querySelectorAll('input[name="theme-file"]:checked'),
    ].map((el) => el.value);
  if (op === "publish" || op === "revert")
    data.confirmation = $("#publish-name").value;
  let result;
  try {
    result = await api("theme/" + (op === "recover" ? "duplicate" : op), data);
  } catch (error) {
    if (op === "apply" || op === "restore") {
      showWorkspace(
        await api("theme/workspace?run=" + encodeURIComponent(workspace.id)),
      );
    }
    throw error;
  }
  await refresh();
  showWorkspace(result);
}
function scanResults() {
  return panel(
    "Recorded scans",
    state.scans.length
      ? table(
          ["Run", "Started (UTC)", "State", "Successful", "Failed", ""],
          state.scans.map((s) => [
            "#" + s.id,
            esc(s.started),
            pill(s.status),
            s.done,
            s.failed,
            btn("Inspect measurements", "run-results", "", s.id),
          ]),
        )
      : empty("Start a storefront scan to collect measurements."),
  );
}

let imageBatch;
const selectedImages = new Set();
let imageSearch = "";
function batchPanel() {
  const rows = state.batches.map((b) => [
    esc(b.created),
    pill(b.state),
    btn("Open batch", "batch-open", "", b.id),
  ]);
  return panel(
    "Image batches",
    rows.length
      ? table(["Created (UTC)", "State", ""], rows)
      : empty("Select images to prepare a batch preview."),
  );
}
function showBatch(batch) {
  imageBatch = batch;
  const cards = batch.items
    .map((i) => {
      const name = esc(i.name || i.asset),
        d = i.details;
      if (!i.change_id)
        return (
          '<div class="row"><strong>' +
          name +
          "</strong>" +
          pill(i.state) +
          "</div><p>" +
          esc(i.error) +
          "</p>"
        );
      return (
        "<details><summary>" +
        name +
        " · " +
        esc(i.state) +
        " · " +
        kb(d.oldBytes - d.newBytes) +
        ' saved in preview</summary><div class="comparison">' +
        ["old", "new"]
          .map(
            (side, j) =>
              '<div><img loading="lazy" alt="' +
              (j ? "Optimized" : "Original") +
              '" src="/api/image-thumb?id=' +
              i.change_id +
              "&side=" +
              side +
              '"><p>' +
              esc((j ? d.newSize : d.oldSize).join(" × ")) +
              " · " +
              kb(j ? d.newBytes : d.oldBytes) +
              "</p></div>",
          )
          .join("") +
        "</div><p>" +
        esc(i.error) +
        "</p></details>"
      );
    })
    .join("");
  const approve =
    batch.state === "preview"
      ? btn("Approve all ready previews", "batch-approve", "primary")
      : "";
  modal(
    "<h2>Image batch</h2>" +
      pill(batch.state) +
      cards +
      approve +
      btn(
        "Refresh progress",
        batch.state === "verifying" ? "batch-verify" : "batch-open",
        "",
        batch.id,
      ),
  );
}
async function batchAction(action, id) {
  if (action === "batch-settings") {
    if (!selectedImages.size || selectedImages.size > 12)
      throw Error("Select one to twelve images.");
    modal(
      "<h2>Preview " +
        selectedImages.size +
        ' images</h2><div class="form"><label>Maximum width (px)<input type="number" id="batch-width" min="1" max="16000" value="1200" required></label><label>Quality<input type="number" id="batch-quality" min="1" max="100" value="80" required></label>' +
        btn("Prepare image previews", "batch-create", "primary") +
        "</div>",
    );
    return;
  }
  if (action === "batch-open") {
    showBatch(await api("image-batch?key=" + encodeURIComponent(id)));
    return;
  }
  let payload;
  if (action === "batch-create") {
    if (
      !$("#batch-width").reportValidity() ||
      !$("#batch-quality").reportValidity()
    )
      return;
    payload = {
      key: crypto.randomUUID(),
      assets: [...selectedImages],
      width: +$("#batch-width").value,
      quality: +$("#batch-quality").value,
    };
  } else payload = { key: imageBatch.id, approval: imageBatch.approval };
  const result = await api("image-batch/" + action.slice(6), payload);
  if (action === "batch-create") selectedImages.clear();
  await refresh();
  showBatch(result);
}
document.addEventListener("change", (e) => {
  if (e.target.name === "batch-image") {
    if (e.target.checked) selectedImages.add(e.target.value);
    else selectedImages.delete(e.target.value);
    $("#batch-count").textContent = selectedImages.size + " selected";
  }
});
document.addEventListener("input", (e) => {
  if (e.target.id === "asset-filter") {
    imageSearch = e.target.value.toLowerCase();
    for (const card of document.querySelectorAll(".gallery .asset"))
      card.hidden = !card.dataset.name.toLowerCase().includes(imageSearch);
  }
});
