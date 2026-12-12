// Bundles the extension entry point into one CommonJS file.
//
// Why a bundler at all: the TOON decoder is ESM-only, and a VS Code extension
// host does not always support `require()` of an ES module. Bundling inlines it
// at build time, so the shipped file is plain CommonJS whatever Node the editor
// ships. `tsc` still typechecks and emits the test files.
import { build } from 'esbuild';

await build({
  entryPoints: ['src/extension.ts'],
  outfile: 'out/extension.js',
  bundle: true,
  platform: 'node',
  format: 'cjs',
  target: 'node18',
  external: ['vscode'],
  sourcemap: true,
  logLevel: 'info',
});
