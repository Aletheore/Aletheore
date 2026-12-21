if (fs.existsSync(filePath)) { // ruleid: javascript-toctou-path-hint
  return fs.readFileSync(filePath, "utf8");
}
fs.accessSync(filePath, fs.constants.R_OK); // ruleid: javascript-toctou-path-hint
return fs.readFileSync(filePath, "utf8");

async function loadAfterAccess(path: string) {
  await fs.promises.access(path, fs.constants.R_OK); // ruleid: javascript-toctou-path-hint
  return await fs.promises.readFile(path, "utf8");
}
