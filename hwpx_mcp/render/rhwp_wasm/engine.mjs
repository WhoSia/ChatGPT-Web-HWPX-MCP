// Shared rhwp start-up for render.mjs and convert.mjs.
import fs from 'node:fs';
import init, { HwpDocument } from '@rhwp/core';

// rhwp asks the host for text widths; this is an estimate, so line breaks can differ from Hancom.
globalThis.measureTextWidth = (font, text) => {
  const px = Number(/([\d.]+)px/.exec(font)?.[1] ?? 12);
  let width = 0;
  for (const ch of text) width += ch.codePointAt(0) > 0x2000 ? px : px * 0.52;
  return width;
};

await init({ module_or_path: fs.readFileSync(new URL(import.meta.resolve('@rhwp/core/rhwp_bg.wasm'))) });

export const open = (path) => new HwpDocument(new Uint8Array(fs.readFileSync(path)));
