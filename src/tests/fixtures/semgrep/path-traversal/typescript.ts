// ruleid-next-line: path-traversal-typescript-hint
fs.writeFileSync(req.body.path, data);
// ok: path-traversal-typescript-hint
fs.writeFileSync("/srv/data/report.txt", data);
