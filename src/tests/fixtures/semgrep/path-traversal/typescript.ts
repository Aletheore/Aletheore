// ruleid-next-line: path-traversal-typescript-hint
fs.writeFileSync(req.body.path, data);
// ok: path-traversal-typescript-hint
fs.writeFileSync("/srv/data/report.txt", data);

const root = "/srv/data";
const containedCandidate: string = req.body.file;
if (path.resolve(root, containedCandidate).startsWith(path.resolve(root) + path.sep)) {
  // ok: path-traversal-typescript-hint
  fs.writeFileSync(containedCandidate, data);
}

function koaDownload(ctx: KoaContext) {
  // ruleid-next-line: path-traversal-typescript-hint
  return fs.readFileSync(ctx.query.file);
  // ok: path-traversal-typescript-hint
  return fs.readFileSync("/srv/data/report.txt");
}
