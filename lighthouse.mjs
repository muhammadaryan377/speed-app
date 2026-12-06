import lighthouse from "lighthouse";
import { desktopConfig } from "lighthouse";
const [url, device, port] = process.argv.slice(2);
const flags = {
  port: Number(port),
  onlyCategories: ["performance"],
  logLevel: "error",
  output: "json",
};
const result = await lighthouse(
  url,
  flags,
  device === "Desktop" ? desktopConfig : undefined,
);
if (!result || result.lhr.runtimeError)
  throw Error(result?.lhr.runtimeError?.message || "Lighthouse failed");
const a = result.lhr.audits;
const value = (key) => a[key]?.numericValue ?? null;
const diagnostics = [
  "unused-javascript",
  "unused-css-rules",
  "unminified-css",
  "unminified-javascript",
  "duplicated-javascript",
];
const findings = [];
for (const key of diagnostics) {
  const audit = a[key];
  for (const item of audit?.details?.items || []) {
    if (!item.url || (item.wastedBytes ?? 0) < 1024) continue;
    findings.push({
      group: key.includes("css") ? "CSS" : "JavaScript",
      title: audit.title,
      resource: item.url,
      evidence:
        Math.round(item.wastedBytes / 1024) +
        " KiB potentially recoverable in this page-load profile. Interactive use requires separate validation.",
      action: "Review asset and test affected journeys",
      level: "Review",
    });
  }
}
process.stdout.write(
  JSON.stringify({
    version: result.lhr.lighthouseVersion,
    metrics: {
      lcp: value("largest-contentful-paint"),
      cls: value("cumulative-layout-shift"),
      fcp: value("first-contentful-paint"),
      tbt: value("total-blocking-time"),
    },
    findings,
  }),
);
