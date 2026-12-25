// Usage: node --liftoff-only render.mjs <input.hwpx|hwp> <pageIndex|first-last> <out.png> [dpi]
import fs from 'node:fs';
import { Resvg } from '@resvg/resvg-js';
import { open } from './engine.mjs';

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

// pageIndex "all" writes <out.png>.0, .1, ... for every page.
const [input, pageArg, output, dpi = '90', svgOutput] = process.argv.slice(2);
const doc = open(input);
const pages = doc.pageCount();

// Loading only the bundled Korean fonts is several times faster than a system scan.
const nanum = '/usr/share/fonts/truetype/nanum';
const noto = '/usr/share/fonts/opentype/noto';
const koreanDir = [nanum, noto].find((dir) => fs.existsSync(dir));
const fontDirs = [koreanDir, '/usr/share/fonts/truetype/dejavu']
  .filter((dir) => dir && fs.existsSync(dir));
const serifFamily = koreanDir === noto ? 'Noto Serif CJK KR' : 'NanumMyeongjo';
const sansSerifFamily = koreanDir === noto ? 'Noto Sans CJK KR' : 'NanumGothic';

const draw = (index, path) => {
  const svg = doc.renderPageSvg(index).replace(/[\uE000-\uF8FF]/g, (c) => glyphs.get(c.charCodeAt(0)) ?? c);
  const image = new Resvg(svg, {
    fitTo: { mode: 'zoom', value: Number(dpi) / 96 },
    background: 'white',
    font: { loadSystemFonts: !koreanDir, fontDirs, defaultFontFamily: serifFamily,
            serifFamily, sansSerifFamily },
  });
  fs.writeFileSync(path, image.render().asPng());
  if (svgOutput && !pageArg.includes('-')) fs.writeFileSync(svgOutput, svg);
};

// "a-b" (0-based, inclusive) writes <out.png>.a … .b; the caller keeps ranges
// short so memory is returned to the system between processes.
const [first, last = first] = String(pageArg).split('-').map(Number);
if (!Number.isInteger(first) || !Number.isInteger(last) || first < 0 || first >= pages || last < first) {
  console.log(JSON.stringify({ pages, error: 'PAGE_OUT_OF_RANGE' }));
} else if (pageArg.includes('-')) {
  for (let i = first; i <= Math.min(last, pages - 1); i += 1) draw(i, `${output}.${i}`);
  console.log(JSON.stringify({ pages }));
} else {
  draw(first, output);
  console.log(JSON.stringify({ pages }));
}
