import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
function transform(filename, source) {
  const r = spawnSync(process.execPath, ["theme-transform.mjs"], {
    input: JSON.stringify({ filename, source }),
    encoding: "utf8",
  });
  assert.equal(r.status, 0, r.stderr);
  return r.stdout;
}
test("Liquid removes only adjacent identical static hints in a head", () => {
  const hint = '<link rel="preconnect" href="https://cdn.example">';
  const conditional = "{% if settings.enabled %}" + hint + "{% endif %}";
  const head = "<head>" + hint + hint + conditional + hint + "</head>";
  assert.equal(
    transform("layout/theme.liquid", head),
    "<head>" + hint + conditional + hint + "</head>",
  );
});
test("CSS keeps custom property values and quoted strings", () => {
  const s = '.a {\n  --gap: 2px  4px;\n  content: "two  words";\n}';
  const output = transform("assets/theme.css", s);
  assert.ok(output.length < s.length);
  assert.match(output, /2px  4px/);
  assert.match(output, /"two  words"/);
});
