for (const match of matches) {
  const content = fs.readFileSync(match.path, "utf8"); // ruleid: javascript-file-read-in-loop
}

const content = fs.readFileSync(path, "utf8");
for (const match of matches) {
  process(content, match);
}
