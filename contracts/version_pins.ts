/**
 * Version-pin preflight contract for ChatGPT Web HWPX MCP.
 *
 * `scripts/promotion_gate.py` checks that the books (CHANGELOG, Product
 * Authority, docs) agree with the served version. CI and smoke scripts also
 * pin the served product/phase as executable literals; bumping the version
 * without editing them turns CI red, which is how the served version stalled
 * for 80 days. This module lists every executable pin of a version identity and
 * tells which files still need the target identity.
 */

export type PinKind = "product" | "phase";
export type PinStatus = "ALIGNED" | "STALE";

export interface VersionIdentity {
  readonly product: string;
  readonly phase: string;
}

export interface PinHit {
  readonly kind: PinKind;
  readonly literal: string;
  readonly line: number;
  readonly column: number;
}

export interface FilePinResult {
  readonly path: string;
  readonly status: PinStatus;
  readonly missing: PinKind[];
  readonly hits: PinHit[];
}

export interface VersionPinReport {
  readonly status: PinStatus;
  readonly source: VersionIdentity;
  readonly target: VersionIdentity;
  readonly files: FilePinResult[];
  readonly counts: { readonly files: number; readonly hits: number; readonly stale: number };
}

export interface ScopedFile {
  readonly path: string;
  readonly text: string;
}

const PRODUCT_LITERAL = /\b\d+\.\d+\.\d+-p\d+\.\d+\b/gi;
const PHASE_LITERAL = /\bP\d+\.\d+\b/g;
const PRODUCT_SHAPE = /^\d+\.\d+\.\d+-p\d+\.\d+$/i;

/** Read the served identity from `server_p2.py` source text. */
export function parseServerIdentity(source: string): VersionIdentity {
  const version = source.match(/^P2_VERSION\s*=\s*["']([^"']+)["']/m);
  const phase = source.match(/^core\.PHASE\s*=\s*["']([^"']+)["']/m);
  if (!version || !phase) {
    throw new Error("version_pins: P2_VERSION or core.PHASE not found in server_p2.py");
  }
  return { product: version[1].trim(), phase: phase[1].trim() };
}

export function phaseFromProduct(product: string): string | null {
  const match = product.trim().match(/-p(\d+)\.(\d+)$/i);
  return match ? `P${match[1]}.${match[2]}` : null;
}

/** Validate a product version string such as `x.y.z-pN.M` and derive its phase. */
export function normalizeIdentity(product: string): VersionIdentity {
  const trimmed = product.trim();
  if (!PRODUCT_SHAPE.test(trimmed)) {
    throw new Error(`version_pins: bad product version "${product}" (expected x.y.z-pN.M)`);
  }
  const phase = phaseFromProduct(trimmed);
  if (!phase) {
    throw new Error(`version_pins: cannot derive a phase from "${product}"`);
  }
  return { product: trimmed, phase };
}

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** True when a phase literal at `prefix` length closes an assertion, not prose. */
function isPhasePinContext(prefix: string): boolean {
  const window = prefix.slice(-120);
  if (!/phase/i.test(window)) {
    return false;
  }
  const tail = window.slice(-24);
  if (/(?:^|[^A-Za-z_])PHASE\s*=\s*\\?["'`]\s*$/.test(tail)) {
    return true;
  }
  if (/(==|!=)\s*\\?["'`]?\s*$/.test(prefix)) {
    return true;
  }
  return / in\s*[\{\[\(][^\)\]\}]*$/.test(window) && /\\?["'`]\s*$/.test(prefix);
}

/** Every executable pin of `source` (product literal or asserted phase literal). */
export function findPins(path: string, text: string, source: VersionIdentity): PinHit[] {
  const hits: PinHit[] = [];
  const product = source.product.toLowerCase();
  const phase = source.phase.toUpperCase();
  const lines = text.split(/\r?\n/);
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index];
    // code-rigor: ignore[G1_NESTED_SCAN] one regex pass per line: O(text) total, no rescan of earlier input.
    for (const match of line.matchAll(PRODUCT_LITERAL)) { // code-rigor: ignore[G1_NESTED_SCAN] linear per line
      if (match[0].toLowerCase() === product) {
        hits.push({ kind: "product", literal: match[0], line: index + 1, column: (match.index ?? 0) + 1 });
      }
    }
    for (const match of line.matchAll(PHASE_LITERAL)) { // code-rigor: ignore[G1_NESTED_SCAN] linear per line
      const column = match.index ?? 0;
      if (match[0].toUpperCase() === phase && isPhasePinContext(line.slice(0, column))) {
        hits.push({ kind: "phase", literal: match[0], line: index + 1, column: column + 1 });
      }
    }
  }
  return hits;
}

/** A pin file is stale when it names `source` but nowhere names the `target` identity. */
export function classifyFile(
  path: string,
  text: string,
  hits: PinHit[],
  target: VersionIdentity,
): FilePinResult {
  if (hits.length === 0) {
    return { path, status: "ALIGNED", missing: [], hits: [] };
  }
  const missing: PinKind[] = [];
  const hasProduct = hits.some((hit) => hit.kind === "product");
  const hasPhase = hits.some((hit) => hit.kind === "phase");
  if (hasProduct && !text.toLowerCase().includes(target.product.toLowerCase())) {
    missing.push("product");
  }
  const phasePattern = new RegExp(`\\b${escapeRegExp(target.phase)}\\b`);
  if (hasPhase && !phasePattern.test(text)) {
    missing.push("phase");
  }
  return { path, status: missing.length > 0 ? "STALE" : "ALIGNED", missing, hits };
}

/** Classify every scoped file and aggregate the preflight verdict. */
export function buildReport(
  source: VersionIdentity,
  target: VersionIdentity,
  files: ScopedFile[],
): VersionPinReport {
  const results: FilePinResult[] = [];
  let hitCount = 0;
  let staleCount = 0;
  for (const file of files) {
    const hits = findPins(file.path, file.text, source);
    if (hits.length === 0) {
      continue;
    }
    const result = classifyFile(file.path, file.text, hits, target);
    results.push(result);
    hitCount += hits.length;
    if (result.status === "STALE") {
      staleCount += 1;
    }
  }
  return {
    status: staleCount > 0 ? "STALE" : "ALIGNED",
    source,
    target,
    files: results,
    counts: { files: results.length, hits: hitCount, stale: staleCount },
  };
}
