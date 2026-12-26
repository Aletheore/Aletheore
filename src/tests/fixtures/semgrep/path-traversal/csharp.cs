// ruleid-next-line: path-traversal-csharp-hint
File.ReadAllText(Request.Query["path"]);
// ok: path-traversal-csharp-hint
File.ReadAllText("/srv/data/report.txt");

var root = "/srv/data";
var candidate = Path.Combine(root, Request.Query["path"]);
if (Path.GetFullPath(candidate).StartsWith(Path.GetFullPath(root) + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)) {
    // ok: path-traversal-csharp-hint
    File.ReadAllText(candidate);
}
