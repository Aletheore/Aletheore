declare const fs: { readFileSync(path: string, encoding?: string): string | Uint8Array };
function implicit(path: string): string | Uint8Array {
  return fs.readFileSync(path); // ruleid: javascript-implicit-text-encoding
}
function explicit(path: string): string | Uint8Array {
  return fs.readFileSync(path, "utf8"); // ok: javascript-implicit-text-encoding
}
