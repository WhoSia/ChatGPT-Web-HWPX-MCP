// Usage: node --liftoff-only render.mjs <input.hwpx|hwp> <pageIndex> <out.svg>
import fs from 'node:fs';
import init, { HwpDocument } from '@rhwp/core';

// rhwp asks the host for text widths; this is an estimate, so line breaks can differ from Hancom.
globalThis.measureTextWidth = (font, text) => {
  const px = Number(/([\d.]+)px/.exec(font)?.[1] ?? 12);
  let width = 0;
  for (const ch of text) width += ch.codePointAt(0) > 0x2000 ? px : px * 0.52;
  return width;
};

const [input, pageArg, output] = process.argv.slice(2);
await init({ module_or_path: fs.readFileSync(new URL(import.meta.resolve('@rhwp/core/rhwp_bg.wasm'))) });
const doc = new HwpDocument(new Uint8Array(fs.readFileSync(input)));
const pages = doc.pageCount();
const page = Number(pageArg);
if (!Number.isInteger(page) || page < 0 || page >= pages) {
  console.log(JSON.stringify({ pages, error: 'PAGE_OUT_OF_RANGE' }));
} else {
  fs.writeFileSync(output, doc.renderPageSvg(page));
  console.log(JSON.stringify({ pages }));
}
