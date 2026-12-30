// Korean personal-identifier scanner. Reads {"texts":[{"id","text"}]} on stdin and
// writes {"findings":[{"id","start","end","kind","masked"}]} on stdout. Offsets are
// Unicode code points, matching the Python inline-edit engine.
//
// Single file on purpose: tsc compiles it for the image, and Node >=22.18 runs the
// source directly in development.

declare const process: any;

type Kind = "resident_id" | "card" | "business_id" | "phone" | "email" | "passport" | "driver" | "account";
type Hit = { start: number; end: number; kind: Kind; masked: string };

const digitsOf = (s: string): string => s.replace(/\D/g, "");

function maskDigits(value: string, keepHead: number, keepTail: number): string {
  const total = digitsOf(value).length;
  let seen = 0;
  return value.replace(/\d/g, (d) => {
    const i = seen++;
    return i < keepHead || i >= total - keepTail ? d : "*";
  });
}

function validBirth(six: string): boolean {
  const month = Number(six.slice(2, 4));
  const day = Number(six.slice(4, 6));
  return month >= 1 && month <= 12 && day >= 1 && day <= 31;
}

function luhn(digits: string): boolean {
  let sum = 0;
  for (let i = 0; i < digits.length; i++) {
    let d = Number(digits[digits.length - 1 - i]);
    if (i % 2 === 1) d = d * 2 > 9 ? d * 2 - 9 : d * 2;
    sum += d;
  }
  return sum % 10 === 0;
}

function businessChecksum(d: string): boolean {
  const weights = [1, 3, 7, 1, 3, 7, 1, 3, 5];
  let sum = weights.reduce((acc, w, i) => acc + w * Number(d[i]), 0);
  sum += Math.floor((Number(d[8]) * 5) / 10);
  return (10 - (sum % 10)) % 10 === Number(d[9]);
}

type Rule = {
  kind: Kind;
  pattern: RegExp;
  accept?: (value: string, before: string) => boolean;
  mask: (value: string) => string;
};

// Order is priority: an earlier rule claims its characters first.
const RULES: Rule[] = [
  {
    kind: "email",
    pattern: /[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+/g,
    mask: (v) => {
      const at = v.indexOf("@");
      return v.slice(0, Math.min(2, at)) + "*".repeat(Math.max(at - 2, 1)) + v.slice(at);
    },
  },
  {
    // Numbers issued since October 2020 have no checksum, so only the date is checked.
    kind: "resident_id",
    pattern: /(?<![\d-])\d{6}\s?-\s?[1-8]\d{6}(?![\d-])/g,
    accept: (v) => validBirth(digitsOf(v)),
    mask: (v) => maskDigits(v, 7, 0),
  },
  {
    kind: "card",
    pattern: /(?<![\d-])(?:\d{4}[- ]){3}\d{3,4}(?![\d-])/g,
    accept: (v) => luhn(digitsOf(v)),
    mask: (v) => maskDigits(v, 4, 4),
  },
  {
    kind: "business_id",
    pattern: /(?<![\d-])\d{3}-\d{2}-\d{5}(?![\d-])/g,
    accept: (v) => businessChecksum(digitsOf(v)),
    mask: (v) => maskDigits(v, 3, 0),
  },
  {
    kind: "driver",
    pattern: /(?<![\d-])\d{2}-\d{2}-\d{6}-\d{2}(?![\d-])/g,
    mask: (v) => maskDigits(v, 4, 2),
  },
  {
    kind: "phone",
    pattern: /(?<![\d-])(?:\+82[- ]?1[016789]|01[016789])[- .]?\d{3,4}[- .]?\d{4}(?![\d-])|(?<![\d-])0(?:50\d|2|[3-6]\d|70)[- )]\s?\d{3,4}[- .]\d{4}(?![\d-])/g,
    mask: (v) => maskDigits(v, v.startsWith("+") ? 4 : v.startsWith("02") ? 2 : 3, 4),
  },
  {
    kind: "passport",
    pattern: /(?<![A-Za-z0-9])[MSRODG](?:\d{8}|\d{3}[A-Z]\d{4})(?![A-Za-z0-9])/g,
    accept: (_v, before) => /여권|passport/i.test(before),
    mask: (v) => v.slice(0, 2) + "*".repeat(v.length - 2),
  },
  {
    // Account numbers have no common shape, so a nearby label is required.
    kind: "account",
    pattern: /(?<![\d-])\d{2,6}(?:-\d{2,7}){1,3}(?![\d-])/g,
    accept: (v, before) => digitsOf(v).length >= 9 && /계좌|은행|뱅크|농협|신협|우체국|예금주|account/i.test(before),
    mask: (v) => maskDigits(v, 0, 4),
  },
];

// `context` carries a label that sits outside the text, such as the cell to the left.
export function scanText(text: string, context = ""): Hit[] {
  const hits: Hit[] = [];
  for (const rule of RULES) {
    for (const match of text.matchAll(rule.pattern)) {
      const value = match[0];
      const start = match.index as number;
      const end = start + value.length;
      if (hits.some((h) => start < h.end && end > h.start)) continue;
      const before = `${context} ${text.slice(Math.max(0, start - 30), start)}`;
      if (rule.accept && !rule.accept(value, before)) continue;
      hits.push({ start, end, kind: rule.kind, masked: rule.mask(value) });
    }
  }
  return hits.sort((a, b) => a.start - b.start);
}

function main(input: string): void {
  const request = JSON.parse(input);
  const findings: unknown[] = [];
  for (const item of request.texts) {
    const text: string = item.text;
    const codePoints = (utf16: number): number => Array.from(text.slice(0, utf16)).length;
    for (const hit of scanText(text, item.context ?? "")) {
      findings.push({ id: item.id, start: codePoints(hit.start), end: codePoints(hit.end), kind: hit.kind, masked: hit.masked });
    }
  }
  process.stdout.write(JSON.stringify({ findings }));
}

let buffer = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", (chunk: string) => (buffer += chunk));
process.stdin.on("end", () => main(buffer));
