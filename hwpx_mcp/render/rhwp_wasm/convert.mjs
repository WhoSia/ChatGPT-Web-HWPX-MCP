// Usage: node --liftoff-only convert.mjs <input.hwp> <out.hwpx>
import fs from 'node:fs';
import { open } from './engine.mjs';

const [input, output] = process.argv.slice(2);
const doc = open(input);
fs.writeFileSync(output, doc.exportHwpx());
console.log(JSON.stringify({ pages: doc.pageCount() }));
