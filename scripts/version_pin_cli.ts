export {};
declare const process: {
  argv: string[];
  stdout: { write(text: string): void };
  stderr: { write(text: string): void };
  exitCode?: number;
};
declare function require(name: string): unknown;

interface FsModule {
  readFileSync(path: string, encoding: string): string;
  writeFileSync(path: string, data: string, encoding: string): void;
  existsSync(path: string): boolean;
  statSync(path: string): { isDirectory(): boolean; isFile(): boolean };
  readdirSync(path: string): string[];
  mkdirSync(path: string, options: { recursive: boolean }): void;
}
interface PathModule {
  join(...parts: string[]): string;
  dirname(path: string): string;
  relative(from: string, to: string): string;
  resolve(...parts: string[]): string;
}

const fs = require("fs") as FsModule;
const path = require("path") as PathModule;
const pins = require("../contracts/version_pins") as typeof import("../contracts/version_pins");

const SCOPE_FILES: string[] = ["server_p2.py", "Dockerfile", "render.yaml"];
const SCOPE_DIRS: Array<{ dir: string; exts: string[] }> = [
  { dir: ".github/workflows", exts: [".yml", ".yaml"] },
  { dir: "scripts", exts: [".py", ".cjs", ".ts", ".mjs"] },
  { dir: "hwpx_mcp", exts: [".py"] },
  { dir: "tests", exts: [".py", ".cjs", ".ts", ".mjs"] },
  { dir: "contracts", exts: [".ts"] },
  { dir: "rust", exts: [".rs"] },
];
const SKIP_DIRS = new Set([".git", ".tmp", "node_modules", "__pycache__", "target", "dist", "build"]);

interface Options {
  repo: string;
  from: string | null;
  to: string | null;
  json: boolean;
  html: string | null;
  help: boolean;
}

const USAGE = `version-pin — version-pin preflight for a HWPX MCP version bump

usage:
  node version_pin_cli.js [--repo PATH] [--from x.y.z-pN.M] [--to x.y.z-pN.M] [--json] [--html FILE]

  --from  identity to look for (default: P2_VERSION/core.PHASE of server_p2.py)
  --to    identity each pin file must name (default: the served identity)
  --json  machine-readable report
  --html  also write a self-contained HTML board of the pin files

exit: 0 aligned · 1 stale pins remain · 2 usage or read error
`;

function parseArgs(argv: string[]): Options {
  const options: Options = { repo: ".", from: null, to: null, json: false, html: null, help: false };
  for (let index = 0; index < argv.length; index += 1) {
    const token = argv[index];
    const value = (): string => {
      index += 1;
      const next = argv[index];
      if (next === undefined) {
        throw new Error(`version_pin_cli: missing value after ${token}`);
      }
      return next;
    };
    if (token === "--repo") options.repo = value();
    else if (token === "--from") options.from = value();
    else if (token === "--to") options.to = value();
    else if (token === "--html") options.html = value();
    else if (token === "--json") options.json = true;
    else if (token === "-h" || token === "--help") options.help = true;
    else throw new Error(`version_pin_cli: unknown argument ${token}`);
  }
  return options;
}

function walk(dir: string, exts: string[], out: string[]): void {
  if (!fs.existsSync(dir) || !fs.statSync(dir).isDirectory()) {
    return;
  }
  for (const name of fs.readdirSync(dir)) {
    const full = path.join(dir, name);
    const stat = fs.statSync(full);
    if (stat.isDirectory()) {
      if (!SKIP_DIRS.has(name)) {
        walk(full, exts, out);
      }
    } else if (stat.isFile() && exts.some((ext) => name.endsWith(ext))) {
      out.push(full);
    }
  }
}

function collectScopedFiles(repo: string): string[] {
  const found: string[] = [];
  for (const name of SCOPE_FILES) {
    const full = path.join(repo, name);
    if (fs.existsSync(full) && fs.statSync(full).isFile()) {
      found.push(full);
    }
  }
  for (const scope of SCOPE_DIRS) {
    walk(path.join(repo, scope.dir), scope.exts, found);
  }
  const unique = Array.from(new Set(found));
  unique.sort();
  return unique;
}

function loadScopedFiles(repo: string): import("../contracts/version_pins").ScopedFile[] {
  return collectScopedFiles(repo).map((full) => ({
    path: path.relative(repo, full).split("\\").join("/"),
    text: fs.readFileSync(full, "utf8"),
  }));
}

function htmlEscape(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function renderHtml(report: import("../contracts/version_pins").VersionPinReport): string {
  const rows = report.files
    .map((file) => {
      const colour = file.status === "STALE" ? "#b3261e" : "#1a7f37";
      const hits = file.hits
        .map((hit) => `${hit.line}·${hit.kind} ${hit.literal}`)
        .join("  ");
      return `<tr><td style="color:${colour};font-weight:700">${file.status}</td><td><code>${htmlEscape(file.path)}</code></td><td>${htmlEscape(hits)}</td></tr>`;
    })
    .join("\n");
  return `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Version-pin preflight — ${htmlEscape(report.status)}</title>
<style>
:root{color-scheme:light dark}body{font:14px/1.45 system-ui,sans-serif;margin:24px;max-width:980px}
table{border-collapse:collapse;width:100%}td,th{padding:6px 8px;border-bottom:1px solid #8884;text-align:left;vertical-align:top}
code{font-family:ui-monospace,monospace;font-size:12.5px}
</style></head><body>
<h1>Version-pin preflight — ${htmlEscape(report.status)}</h1>
<p>source <code>${htmlEscape(report.source.product)} (${htmlEscape(report.source.phase)})</code>
→ target <code>${htmlEscape(report.target.product)} (${htmlEscape(report.target.phase)})</code> ·
files ${report.counts.files} · hits ${report.counts.hits} · stale ${report.counts.stale}</p>
<table><thead><tr><th>status</th><th>file</th><th>pins</th></tr></thead><tbody>
${rows}
</tbody></table></body></html>
`;
}

function printText(report: import("../contracts/version_pins").VersionPinReport): void {
  const lines: string[] = [];
  lines.push(
    `VERSION_PINS ${report.status} source=${report.source.product} (${report.source.phase}) → target=${report.target.product} (${report.target.phase})`,
  );
  lines.push(`files=${report.counts.files} hits=${report.counts.hits} stale=${report.counts.stale}`);
  for (const file of report.files) {
    const suffix = file.missing.length > 0 ? ` missing=${file.missing.join(",")}` : "";
    lines.push(`  ${file.status === "STALE" ? "STALE" : "ok   "} ${file.path}${suffix}`);
    for (const hit of file.hits) {
      lines.push(`        :${hit.line} ${hit.kind} ${hit.literal}`);
    }
  }
  if (report.status === "STALE") {
    lines.push(
      `hint: update the STALE files to ${report.target.product} / ${report.target.phase} (workflow edits are owner-side), then re-run.`,
    );
  }
  process.stdout.write(lines.join("\n") + "\n");
}

function run(argv: string[]): number {
  const options = parseArgs(argv);
  if (options.help) {
    process.stdout.write(USAGE);
    return 2;
  }
  const repo = path.resolve(options.repo);
  const serverFile = path.join(repo, "server_p2.py");
  if (!fs.existsSync(serverFile)) {
    throw new Error(`version_pin_cli: server_p2.py not found under ${repo}`);
  }
  const served = pins.parseServerIdentity(fs.readFileSync(serverFile, "utf8"));
  const source = options.from ? pins.normalizeIdentity(options.from) : served;
  const target = options.to ? pins.normalizeIdentity(options.to) : served;
  const report = pins.buildReport(source, target, loadScopedFiles(repo));
  if (options.json) {
    process.stdout.write(JSON.stringify(report, null, 2) + "\n");
  } else {
    printText(report);
  }
  if (options.html) {
    const out = path.resolve(options.html);
    fs.mkdirSync(path.dirname(out), { recursive: true });
    fs.writeFileSync(out, renderHtml(report), "utf8");
  }
  return report.status === "ALIGNED" ? 0 : 1;
}

try {
  process.exitCode = run(process.argv.slice(2));
} catch (error) {
  const message = error instanceof Error ? error.message : String(error);
  process.stderr.write(`version_pin_cli: ${message}\n`);
  process.exitCode = 2;
}
