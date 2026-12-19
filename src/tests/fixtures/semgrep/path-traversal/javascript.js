// ruleid-next-line: path-traversal-javascript-hint
fs.readFileSync(req.query.path);
// ok: path-traversal-javascript-hint
fs.readFileSync("/srv/data/report.txt");

function koaDownload(ctx) {
  // ruleid-next-line: path-traversal-javascript-hint
  return fs.readFileSync(ctx.params.file);
  // ok: path-traversal-javascript-hint
  return fs.readFileSync("/srv/data/report.txt");
}
