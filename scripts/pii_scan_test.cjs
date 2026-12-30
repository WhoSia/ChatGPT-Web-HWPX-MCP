// node scripts/pii_scan_test.cjs [path to pii_scan.ts or compiled .js]
// Every number below is made up.
const assert = require("node:assert");
const { execFileSync } = require("node:child_process");
const runtime = process.argv[2] || "contracts/pii_scan.ts";

const scan = (text, context) =>
  JSON.parse(execFileSync(process.execPath, [runtime], { input: JSON.stringify({ texts: [{ id: "t", text, context }] }) })).findings;
const kinds = (text, context) => scan(text, context).map((f) => f.kind);

assert.deepStrictEqual(kinds("주민등록번호 900101-1234567"), ["resident_id"]);
assert.strictEqual(scan("900101-1234567")[0].masked, "900101-1******");
assert.deepStrictEqual(kinds("901301-1234567"), [], "month 13 is not a birth date");
assert.strictEqual(scan("연락처 010-1234-5678")[0].masked, "010-****-5678");
assert.deepStrictEqual(kinds("02-123-4567, 055 123 4567"), ["phone", "phone"]);
assert.strictEqual(scan("0502-384-5344")[0].masked, "050*-***-5344", "virtual fax numbers");
assert.deepStrictEqual(kinds("1577-0990"), [], "a representative number is not personal");
assert.deepStrictEqual(kinds("hong.gildong@example.co.kr"), ["email"]);
assert.deepStrictEqual(kinds("4111-1111-1111-1111"), ["card"]);
assert.deepStrictEqual(kinds("4111-1111-1111-1112"), []);
assert.deepStrictEqual(kinds("123-45-67891"), ["business_id"]);
assert.deepStrictEqual(kinds("123-45-67890"), []);
assert.deepStrictEqual(kinds("123-456-789012"), [], "no label, not an account");
assert.deepStrictEqual(kinds("123-456-789012", "입금 계좌"), ["account"]);
assert.deepStrictEqual(kinds("M12345678"), []);
assert.deepStrictEqual(kinds("여권번호 M12345678"), ["passport"]);
assert.deepStrictEqual(kinds("2026-12-31, 1,500,000원, 제3조 2026-000123"), []);
// Offsets count code points, so a character outside the BMP counts once.
assert.strictEqual(scan("😀 010-1234-5678")[0].start, 2);
console.log("PII scan: PASS");
