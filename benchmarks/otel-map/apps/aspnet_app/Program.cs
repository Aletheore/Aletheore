using System.Reflection;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.Controllers;
using Microsoft.AspNetCore.Routing;
using OpenTelemetry.Resources;
using OpenTelemetry.Trace;

var builder = WebApplication.CreateBuilder(args);
builder.Logging.ClearProviders();
builder.Services.AddControllers();
builder.Services.AddOpenTelemetry()
    .ConfigureResource(r => r.AddService("otel-map-aspnet"))
    .WithTracing(t => t.AddAspNetCoreInstrumentation()
        .AddOtlpExporter(o =>
        {
            o.Endpoint = new Uri(Environment.GetEnvironmentVariable("OTEL_COLLECTOR") + "/v1/traces");
            o.Protocol = OpenTelemetry.Exporter.OtlpExportProtocol.HttpProtobuf;
        }));
var app = builder.Build();
app.Urls.Add("http://127.0.0.1:" + args[0]);

app.UseRouting();
// Ground truth comes from ASP.NET's own endpoint routing, not from Aletheore.
app.Use(async (ctx, next) =>
{
    if (ctx.GetEndpoint() is RouteEndpoint ep)
    {
        var method = ep.Metadata.GetMetadata<ControllerActionDescriptor>()?.MethodInfo.Name
                     ?? ep.Metadata.GetMetadata<MethodInfo>()?.Name ?? "?";
        ctx.Response.Headers["X-Truth-Route"] = "/" + ep.RoutePattern.RawText!.TrimStart('/');
        ctx.Response.Headers["X-Truth-Handler"] = method;
        ctx.Response.Headers["X-Truth-File"] = "Program.cs";
    }
    await next();
});

app.MapGet("/", Handlers.Index);
app.MapGet("/health", Handlers.Health);
app.MapControllers();
app.Run();

static class Handlers
{
    public static IResult Index() => Results.Json(new { ok = true });
    public static IResult Health() => Results.Json(new { ok = true });
}

[ApiController]
public class UsersController : ControllerBase
{
    [HttpGet("users/me")]
    public IActionResult Me() => Ok(new { me = true });

    [HttpGet("users/{id:int}")]
    public IActionResult GetUser(int id) => Ok(new { id });

    [HttpGet("users/{uid}/posts/{pid}")]
    [HttpDelete("users/{uid}/posts/{pid}")]
    public IActionResult UserPost(string uid, string pid) => Ok(new { uid, pid });

    [HttpGet("files/{**name}")]
    public IActionResult GetFile(string name) => Ok(new { name });
}

[ApiController]
[Route("orders")]
public class OrdersController : ControllerBase
{
    [HttpPost]
    public IActionResult CreateOrder() => StatusCode(201, new { created = true });
}

[ApiController]
[Route("api/v1/[controller]")]
public class ItemsController : ControllerBase
{
    [HttpGet]
    public IActionResult ListItems() => Ok(new { items = Array.Empty<string>() });

    [HttpGet("{id:int}")]
    public IActionResult GetItem(int id) => Ok(new { id });
}
