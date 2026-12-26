import { writeFileSync } from "node:fs";
import path from "node:path";

function unpack(entry: { fileName: string }, destination: string) {
  const output = path.join(destination, entry.fileName);
  writeFileSync(output, "data"); // ruleid: javascript-archive-path-traversal
}

function writeGeneratedName(entry: { fileName: string }, destination: string) {
  const output = path.join(destination, crypto.randomUUID());
  writeFileSync(output, "data"); // ok: javascript-archive-path-traversal
}

function writeMemberBasename(entry: { fileName: string }, destination: string) {
  const output = path.join(destination, path.basename(entry.fileName));
  writeFileSync(output, "data"); // ruleid: javascript-archive-path-traversal
}
