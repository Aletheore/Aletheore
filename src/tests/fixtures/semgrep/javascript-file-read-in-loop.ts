declare const fs: { readFileSync(path: string, encoding: string): string };
declare const matches: Array<{ path: string }>;
for (const match of matches) {
  const content = fs.readFileSync(match.path, "utf8"); // ruleid: javascript-file-read-in-loop
}
const cached = fs.readFileSync("one-file", "utf8");
for (const match of matches) { consume(cached, match); }
