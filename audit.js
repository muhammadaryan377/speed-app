async () => {
  const nav = performance.getEntriesByType("navigation")[0];
  const resources = performance.getEntriesByType("resource");
  const stats = window.__speed;
  const entries = resources.map((r) => ({
    url: r.name,
    type: r.initiatorType,
    bytes: r.encodedBodySize,
    ms: Math.round(r.duration),
  }));
  const findings = [];
  const add = (group, title, resource, evidence, action, level = "Review") =>
    findings.push({ group, title, resource, evidence, action, level });
  const imgs = [...document.images];
  for (const img of imgs) {
    const rect = img.getBoundingClientRect();
    if (!rect.width) continue;
    const url = img.currentSrc || img.src;
    if (img.naturalWidth > rect.width * devicePixelRatio * 1.5)
      add(
        "Images",
        "Oversized image delivery",
        url,
        Math.round(rect.width) +
          " CSS pixels displayed at " +
          devicePixelRatio +
          "× density; intrinsic width " +
          img.naturalWidth +
          " px.",
        "Review responsive sizing",
        "High",
      );
    if (rect.top >= innerHeight && img.loading !== "lazy")
      add(
        "Loading",
        "Offscreen image loads eagerly",
        url,
        "Image starts " +
          Math.round(rect.top) +
          " px below the viewport origin.",
        "Review lazy loading",
      );
    if (rect.top < innerHeight && rect.bottom > 0 && img.loading === "lazy")
      add(
        "Images",
        "Visible image is lazy-loaded",
        url,
        "Visible during first render.",
        "Review loading priority",
        "High",
      );
    if (!img.hasAttribute("height") && !img.hasAttribute("width"))
      add(
        "Layout",
        "Image has no intrinsic dimensions",
        url,
        "Width and height attributes are missing. Check CSS space reservation.",
        "Inspect layout",
      );
  }
  for (const s of document.querySelectorAll("script[src]")) {
    if (
      !s.defer &&
      !s.async &&
      s.type !== "module" &&
      document.head.contains(s)
    )
      add(
        "JavaScript",
        "Parser-blocking script",
        s.src,
        "Classic script in document head.",
        "Inspect dependencies",
      );
    if (new URL(s.src).origin !== location.origin)
      add(
        "Third-party",
        "External script dependency",
        s.src,
        "External origin. Confirm provider and required journeys.",
        "Review integration",
      );
  }
  const seen = new Set();
  for (const s of document.querySelectorAll(
    "script[src],link[rel=stylesheet]",
  )) {
    const url = s.src || s.href;
    if (seen.has(url))
      add(
        s.src ? "JavaScript" : "CSS",
        "Repeated resource reference",
        url,
        "Same URL appears multiple times in the document.",
        "Verify duplicate",
      );
    seen.add(url);
  }
  const blocking = resources.filter(
    (r) =>
      r.renderBlockingStatus === "blocking" &&
      (r.initiatorType === "link" || r.name.includes(".css")),
  );
  for (const r of blocking)
    add(
      "CSS",
      "Render-blocking stylesheet",
      r.name,
      "Request duration " + Math.round(r.duration) + " ms.",
      "Inspect critical styles",
    );
  const fonts = entries.filter((r) => /\.(woff2?|ttf|otf)(\?|$)/i.test(r.url));
  for (const f of fonts.filter((f) => !f.url.includes(".woff2")))
    add(
      "Fonts",
      "Review font format",
      f.url,
      "Downloaded font resource uses a legacy format.",
      "Review WOFF2 availability",
    );
  const dom = document.querySelectorAll("*").length;
  if (dom > 1400)
    add(
      "HTML / Liquid",
      "Large rendered document",
      location.href,
      dom + " DOM elements. Review repeated sections in the theme.",
      "Inspect theme",
    );
  for (const el of document.querySelectorAll("iframe,video"))
    if (
      el.getBoundingClientRect().top >= innerHeight &&
      el.loading !== "lazy" &&
      el.preload !== "none"
    )
      add(
        "Loading",
        "Eager offscreen embed",
        el.src || location.href,
        "Embed is outside the initial viewport.",
        "Inspect loading",
      );
  if (stats.tbt > 100)
    add(
      "JavaScript",
      "Long main-thread tasks",
      location.href,
      Math.round(stats.tbt) + " ms of blocking during the observation window.",
      "Profile long tasks",
      "High",
    );
  if (stats.cls > 0.1)
    add(
      "Layout",
      "Visible layout shifts",
      location.href,
      "Maximum layout shift session " + stats.cls.toFixed(3) + ".",
      "Inspect moving elements",
      "High",
    );
  return {
    title: document.title,
    metrics: {
      lcp: stats.lcp || null,
      cls: stats.cls,
      tbt: Math.round(stats.tbt),
      fcp:
        performance.getEntriesByName("first-contentful-paint")[0]?.startTime ||
        null,
      ttfb: nav?.responseStart,
      cssBlocking: Math.round(blocking.reduce((n, r) => n + r.duration, 0)),
      dom,
    },
    findings,
    resources: entries,
    links: [
      ...new Set([...document.querySelectorAll("a[href]")].map((a) => a.href)),
    ],
  };
};
