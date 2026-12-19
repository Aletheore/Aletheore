// ruleid-next-line: path-traversal-typescript-hint
fs.writeFileSync(req.body.path, data);
// ok: path-traversal-typescript-hint
fs.writeFileSync("/srv/data/report.txt", data);

function koaDownload(ctx: KoaContext) {
  // ruleid-next-line: path-traversal-typescript-hint
  return fs.readFileSync(ctx.query.file);
  // ok: path-traversal-typescript-hint
  return fs.readFileSync("/srv/data/report.txt");
}
