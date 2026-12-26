using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;

class ProfileController : Controller {
    public string Render(HttpRequest request) {
        return $"<p>{Html.Raw(request.Query["name"])}</p>"; // ruleid: csharp-xss-taint
    }
}
