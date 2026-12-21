if (fs.existsSync(markerPath)) { // ok: javascript-toctou-path-hint
  return fs.readFileSync(filePath, "utf8");
}
return fs.readFileSync(filePath, "utf8"); // ok: javascript-toctou-path-hint
