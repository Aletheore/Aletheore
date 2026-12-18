// ruleid-next-line: path-traversal-csharp-hint
File.ReadAllText(Request.Query["path"]);
// ok: path-traversal-csharp-hint
File.ReadAllText("/srv/data/report.txt");
