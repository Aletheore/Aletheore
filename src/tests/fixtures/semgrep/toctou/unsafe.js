if (fs.existsSync(filePath)) { // ruleid: javascript-toctou-path-hint
  return fs.readFileSync(filePath, "utf8");
}
