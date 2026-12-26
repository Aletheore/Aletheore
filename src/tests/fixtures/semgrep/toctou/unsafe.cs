if (File.Exists(path)) { // ruleid: csharp-toctou-path-hint
    return File.ReadAllText(path);
}
