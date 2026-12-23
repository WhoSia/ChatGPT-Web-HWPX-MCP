// Usage: node --liftoff-only render.mjs <input.hwpx|hwp> <pageIndex> <out.png> [dpi]
import fs from 'node:fs';
import init, { HwpDocument } from '@rhwp/core';
import { Resvg } from '@resvg/resvg-js';

// rhwp emits equation glyphs as HancomEQN private-use code points; without
// that font they draw as blanks. Observed code points only.
const glyphs = new Map();
const map = (from, chars) => [...chars].forEach((c, i) => glyphs.set(from + i, c));
map(0xE000, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ');
map(0xE0E5, 'abcdefghijklmnopqrstuvwxyz');
map(0xE034, '1234567890');
map(0xE044, '()\u2212=+');
map(0xE04F, ':');
map(0xE052, ',');
glyphs.set(0xE055, '&lt;').set(0xE056, '&gt;');

// rhwp asks the host for text widths; this is an estimate, so line breaks can differ from Hancom.
globalThis.measureTextWidth = (font, text) => {
  const px = Number(/([\d.]+)px/.exec(font)?.[1] ?? 12);
  let width = 0;
  for (const ch of text) width += ch.codePointAt(0) > 0x2000 ? px : px * 0.52;
  return width;
};

const [input, pageArg, output, dpi = '90'] = process.argv.slice(2);
await init({ module_or_path: fs.readFileSync(new URL(import.meta.resolve('@rhwp/core/rhwp_bg.wasm'))) });
const doc = new HwpDocument(new Uint8Array(fs.readFileSync(input)));
const pages = doc.pageCount();
const page = Number(pageArg);
if (!Number.isInteger(page) || page < 0 || page >= pages) {
  console.log(JSON.stringify({ pages, error: 'PAGE_OUT_OF_RANGE' }));
} else {
  const svg = doc.renderPageSvg(page).replace(/[\uE000-\uF8FF]/g, (c) => glyphs.get(c.charCodeAt(0)) ?? c);
  const image = new Resvg(svg, {
    fitTo: { mode: 'zoom', value: Number(dpi) / 96 },
    background: 'white',
    font: { loadSystemFonts: true, defaultFontFamily: 'NanumMyeongjo',
            serifFamily: 'NanumMyeongjo', sansSerifFamily: 'NanumGothic' },
  });
  fs.writeFileSync(output, image.render().asPng());
  console.log(JSON.stringify({ pages }));
}
