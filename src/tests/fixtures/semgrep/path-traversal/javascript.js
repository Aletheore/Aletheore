// ruleid-next-line: path-traversal-javascript-hint
fs.readFileSync(req.query.path);
// ok: path-traversal-javascript-hint
fs.readFileSync("/srv/data/report.txt");

const root = "/srv/data";
const containedCandidate = req.query.file;
if (path.resolve(root, containedCandidate).startsWith(path.resolve(root) + path.sep)) {
  // ok: path-traversal-javascript-hint
  fs.readFileSync(containedCandidate);
}

function koaDownload(ctx) {
  // ruleid-next-line: path-traversal-javascript-hint
  return fs.readFileSync(ctx.params.file);
  // ok: path-traversal-javascript-hint
  return fs.readFileSync("/srv/data/report.txt");
}
