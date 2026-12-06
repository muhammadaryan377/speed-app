import { readFileSync } from "node:fs";
import { toLiquidHtmlAST } from "@shopify/liquid-html-parser";
import postcss from "postcss";
import { minify } from "terser";

const { filename, source } = JSON.parse(readFileSync(0, "utf8"));
if (!filename.endsWith(".liquid") && /sourceMappingURL|\{[%{]/.test(source))
  throw Error("Generated or templated asset requires manual review");
let content;
if (filename.endsWith(".css")) {
  const root = postcss.parse(source);
  root.walk((node) => {
    // Keep all values, selectors, strings, comments and at-rule parameters intact.
    node.raws.before = "";
    if (node.nodes) node.raws.after = "";
  });
  root.raws.after = "";
  content = root.toString();
} else if (filename.endsWith(".js")) {
  const result = await minify(source, {
    compress: false,
    mangle: false,
    format: { comments: "all", inline_script: false },
  });
  content = result.code;
} else if (filename.endsWith(".liquid")) {
  const document = toLiquidHtmlAST(source, { mode: "strict" });
  const ranges = [];
  const literal = (parts) =>
    parts?.length === 1 && parts[0].type === "TextNode" ? parts[0].value : null;
  function visit(node) {
    if (node.type === "HtmlElement" && literal(node.name) === "head") {
      let previous = null;
      for (const child of node.children) {
        if (child.type === "TextNode" && !child.value.trim()) continue;
        const tag = source.slice(child.position.start, child.position.end);
        const attributes = child.attributes || [];
        const rel = attributes.find((a) => literal(a.name) === "rel");
        const href = attributes.find((a) => literal(a.name) === "href");
        const plain = attributes.every(
          (a) =>
            ["rel", "href", "crossorigin"].includes(literal(a.name)) &&
            (a.type === "AttrEmpty" || literal(a.value) !== null),
        );
        const hint =
          child.type === "HtmlVoidElement" &&
          child.name === "link" &&
          plain &&
          ["preconnect", "dns-prefetch"].includes(literal(rel?.value)) &&
          !!literal(href?.value);
        if (hint && tag === previous) ranges.push(child.position);
        previous = hint ? tag : null;
      }
    }
    for (const child of node.children || []) visit(child);
  }
  visit(document);
  content = source;
  for (const range of ranges.reverse())
    content = content.slice(0, range.start) + content.slice(range.end);
  toLiquidHtmlAST(content, { mode: "strict" });
} else throw Error("Unsupported asset");
process.stdout.write(content);
