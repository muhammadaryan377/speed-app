window.__speed = { lcp: 0, cls: 0, tbt: 0 };
(() => {
  let start = -Infinity,
    last = -Infinity,
    total = 0;
  for (const type of ["largest-contentful-paint", "layout-shift", "longtask"]) {
    try {
      new PerformanceObserver((list) => {
        for (const e of list.getEntries()) {
          if (type === "largest-contentful-paint")
            window.__speed.lcp = e.startTime;
          if (type === "layout-shift" && !e.hadRecentInput) {
            if (e.startTime - last > 1000 || e.startTime - start >= 5000) {
              start = e.startTime;
              total = 0;
            }
            last = e.startTime;
            total += e.value;
            window.__speed.cls = Math.max(total, window.__speed.cls);
          }
          if (type === "longtask")
            window.__speed.tbt += Math.max(0, e.duration - 50);
        }
      }).observe({ type, buffered: true });
    } catch {}
  }
})();
