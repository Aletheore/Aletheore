if (File.Exists(marker)) { // ok: csharp-toctou-path-hint
    return File.ReadAllText(path);
}
return File.ReadAllText(path); // ok: csharp-toctou-path-hint
