// ruleid-next-line: header-log-injection-csharp-hint
Response.Headers.Add("X-Name", Request.Query["name"]);
// ok: header-log-injection-csharp-hint
Response.Headers.Add("X-Name", "safe");
