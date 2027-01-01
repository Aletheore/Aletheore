using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using System.Net;

class ProfileController : Controller {
    public string Render(HttpRequest request) {
        return $"<p>{WebUtility.HtmlEncode(request.Query["name"])}</p>"; // ok: csharp-xss-taint
    }
}
