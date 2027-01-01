if (fs.existsSync(markerPath)) { // ok: javascript-toctou-path-hint
  return fs.readFileSync(filePath, "utf8");
}
return fs.readFileSync(filePath, "utf8"); // ok: javascript-toctou-path-hint
fs.accessSync(markerPath, fs.constants.R_OK); // ok: javascript-toctou-path-hint
return fs.readFileSync(filePath, "utf8");

async function loadAfterAccess(path: string, marker: string) {
  await fs.promises.access(marker, fs.constants.R_OK); // ok: javascript-toctou-path-hint
  return await fs.promises.readFile(path, "utf8");
}

fs.access(markerPath, fs.constants.R_OK, (err: Error | null) => { // ok: javascript-toctou-path-hint
  if (err) return;
  fs.readFile(filePath, "utf8", callback);
});
