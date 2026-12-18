// ruleid-next-line: path-traversal-javascript-hint
fs.readFileSync(req.query.path);
// ok: path-traversal-javascript-hint
fs.readFileSync("/srv/data/report.txt");
