import { readFile, mkdir } from 'node:fs/promises';
import Ajv from 'ajv';
import standalone from 'ajv/dist/standalone/index.js';
import { build } from 'esbuild';

const contract = JSON.parse(await readFile(new URL('../docs/phase6-openapi.json', import.meta.url), 'utf8'));
function dateTimePatterns(node) {
  if (!node || typeof node !== 'object') return;
  if (node.format === 'date-time') {
    delete node.format;
    node.pattern = '^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}(?:\\.\\d+)?(?:Z|[+-]\\d{2}:\\d{2})$';
  }
  for (const child of Object.values(node)) dateTimePatterns(child);
}
dateTimePatterns(contract.components);
const id = 'https://clear-air-window.local/openapi';
const ajv = new Ajv({ strict: false, code: { source: true, esm: true } });
ajv.addSchema({ $id: id, components: contract.components });
const names = ['RecommendationResponse','Explanation','LocationForecast','StationView','Health'];
const exports = Object.fromEntries(names.map(name => {
  const key = `https://clear-air-window.local/validate/${name}`;
  ajv.addSchema({ $id: key, $ref: `${id}#/components/schemas/${name}` });
  return [`validate${name}`,key];
}));
await mkdir('src/types', { recursive: true });
await build({
  stdin: { contents: standalone(ajv,exports), resolveDir: process.cwd(), sourcefile: 'api-validators.js' },
  outfile: 'src/types/validators.js', bundle: true, minify: true, format: 'esm', platform: 'browser',
});
