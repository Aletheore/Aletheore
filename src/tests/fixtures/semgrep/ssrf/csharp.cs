// ruleid-next-line: ssrf-csharp-hint
client.GetAsync(Request.Query["url"]);
// ok: ssrf-csharp-hint
client.GetAsync("https://api.example.test/status");
// ok: ssrf-csharp-hint -- a Uri value alone is not a network request
new Uri(Request.Query["url"]);
var parsedTarget = new Uri(Request.Query["url"]);
// ruleid-next-line: ssrf-csharp-hint
client.GetAsync(parsedTarget);
