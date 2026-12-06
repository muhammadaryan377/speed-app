import globals from "globals";
const shared = Object.fromEntries(
  "state esc pill btn panel table empty select modal api refresh kb sec $ batchPanel workspaces scanResults imageSearch selectedImages batchAction themeAction"
    .split(" ")
    .map((name) => [name, "readonly"]),
);
export default [
  { ignores: ["node_modules/**", "data/**"] },
  {
    rules: {
      "no-undef": "error",
      "no-unreachable": "error",
      "no-dupe-keys": "error",
      "no-duplicate-case": "error",
      "no-func-assign": "error",
      "valid-typeof": "error",
      "no-unsafe-finally": "error",
    },
  },
  {
    files: ["static/*.js", "audit.js", "observer.js"],
    languageOptions: {
      sourceType: "script",
      globals: { ...globals.browser, ...shared },
    },
  },
  {
    files: ["*.mjs", "tests/*.mjs", "eslint.config.js"],
    languageOptions: { globals: globals.node },
  },
];
