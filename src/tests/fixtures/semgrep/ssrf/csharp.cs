// ruleid-next-line: ssrf-csharp-hint
client.GetAsync(Request.Query["url"]);
// ok: ssrf-csharp-hint
client.GetAsync("https://api.example.test/status");
