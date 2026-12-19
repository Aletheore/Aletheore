// Regression fixture for the csharp-process-start-command-injection Semgrep rule.
// Positive cases must match; negative cases must stay silent.

using System.Diagnostics;
using Microsoft.AspNetCore.Mvc;

namespace Demo
{
    public class Upload
    {
        public string FileName { get; set; }
        public string Arguments { get; set; }
    }

    public class UploadDto
    {
        public string FileName { get; set; }
    }

    public class RunController : ControllerBase
    {
        public IActionResult StartFromQuery()
        {
            // ruleid: csharp-process-start-command-injection
            Process.Start(Request.Query["cmd"]);
            return Ok();
        }

        public IActionResult StartFileAndQueryArgs()
        {
            // ruleid: csharp-process-start-command-injection
            Process.Start("tool.exe", Request.Query["args"]);
            return Ok();
        }

        public IActionResult StartQueryExecutableWithFixedArgs()
        {
            // ruleid: csharp-process-start-command-injection
            Process.Start(Request.Query["exe"], "--version");
            return Ok();
        }

        public IActionResult StartFromForm()
        {
            var program = Request.Form["program"];
            // ruleid: csharp-process-start-command-injection
            System.Diagnostics.Process.Start(program);
            return Ok();
        }

        public IActionResult StartFromHeader()
        {
            // ruleid: csharp-process-start-command-injection
            Process.Start("tool.exe", Request.Headers["X-Args"]);
            return Ok();
        }

        public IActionResult StartConcatenated()
        {
            // ruleid: csharp-process-start-command-injection
            Process.Start("tool.exe", "--name " + Request.Query["name"]);
            return Ok();
        }

        public IActionResult StartInterpolated()
        {
            var name = Request.Form["name"];
            // ruleid: csharp-process-start-command-injection
            Process.Start("tool.exe", $"--name {name}");
            return Ok();
        }

        public IActionResult InitializerArguments()
        {
            var psi = new ProcessStartInfo
            {
                FileName = "tool.exe",
                // ruleid: csharp-process-start-command-injection
                Arguments = Request.Query["args"],
                UseShellExecute = false
            };
            Process.Start(psi);
            return Ok();
        }

        public IActionResult InitializerFileName()
        {
            var psi = new ProcessStartInfo
            {
                // ruleid: csharp-process-start-command-injection
                FileName = Request.Form["exe"],
                Arguments = "--version"
            };
            Process.Start(psi);
            return Ok();
        }

        public IActionResult InitializerInterpolated()
        {
            var psi = new ProcessStartInfo
            {
                FileName = "tool.exe",
                // ruleid: csharp-process-start-command-injection
                Arguments = $"--input {Request.Query["file"]}"
            };
            Process.Start(psi);
            return Ok();
        }

        public IActionResult AssignedArguments()
        {
            var psi = new ProcessStartInfo("tool.exe");
            // ruleid: csharp-process-start-command-injection
            psi.Arguments = "--input " + Request.Query["file"];
            Process.Start(psi);
            return Ok();
        }

        public IActionResult AssignedFileName()
        {
            var psi = new ProcessStartInfo();
            // ruleid: csharp-process-start-command-injection
            psi.FileName = Request.Headers["X-Exe"];
            Process.Start(psi);
            return Ok();
        }

        public IActionResult ConstructorArguments()
        {
            // ruleid: csharp-process-start-command-injection
            var psi = new ProcessStartInfo("tool.exe", Request.Query["args"]);
            Process.Start(psi);
            return Ok();
        }

        public IActionResult ConstructorFileName()
        {
            // ruleid: csharp-process-start-command-injection
            var psi = new ProcessStartInfo(Request.Form["exe"]);
            Process.Start(psi);
            return Ok();
        }

        public IActionResult FromQueryParameter([FromQuery] string args)
        {
            // ruleid: csharp-process-start-command-injection
            Process.Start("tool.exe", args);
            return Ok();
        }

        public IActionResult FromQueryNamed([FromQuery(Name = "a")] string args)
        {
            // ruleid: csharp-process-start-command-injection
            Process.Start("tool.exe", "--x " + args);
            return Ok();
        }

        public IActionResult FromFormParameter([FromForm] string exe)
        {
            // ruleid: csharp-process-start-command-injection
            Process.Start(exe);
            return Ok();
        }

        public IActionResult FromBodyParameter([FromBody] string args)
        {
            var psi = new ProcessStartInfo { FileName = "tool.exe" };
            // ruleid: csharp-process-start-command-injection
            psi.Arguments = $"--body {args}";
            Process.Start(psi);
            return Ok();
        }

        public IActionResult VarTypedAssignment()
        {
            var psi = new ProcessStartInfo();
            // ruleid: csharp-process-start-command-injection
            psi.Arguments = Request.Query["args"];
            Process.Start(psi);
            return Ok();
        }

        public IActionResult ExplicitTypedAssignment()
        {
            ProcessStartInfo psi = new ProcessStartInfo("tool.exe");
            // ruleid: csharp-process-start-command-injection
            psi.Arguments = Request.Query["args"];
            Process.Start(psi);
            return Ok();
        }

        public IActionResult FullyQualifiedAssignment()
        {
            var psi = new System.Diagnostics.ProcessStartInfo();
            // ruleid: csharp-process-start-command-injection
            psi.FileName = Request.Form["exe"];
            Process.Start(psi);
            return Ok();
        }

        public IActionResult ProcessStartInfoProperty()
        {
            var p = new Process();
            // ruleid: csharp-process-start-command-injection
            p.StartInfo.Arguments = Request.Query["args"];
            p.Start();
            return Ok();
        }

        public IActionResult ProcessStartInfoFileName()
        {
            Process p = new Process();
            // ruleid: csharp-process-start-command-injection
            p.StartInfo.FileName = Request.Query["exe"];
            p.Start();
            return Ok();
        }

        public IActionResult ContextQuery()
        {
            // ruleid: csharp-process-start-command-injection
            Process.Start(HttpContext.Request.Query["cmd"]);
            return Ok();
        }

        public IActionResult ThisRequestForm()
        {
            // ruleid: csharp-process-start-command-injection
            Process.Start("tool.exe", this.Request.Form["args"]);
            return Ok();
        }

        public IActionResult CtorWithInitializerArguments()
        {
            var psi = new ProcessStartInfo("x")
            {
                // ruleid: csharp-process-start-command-injection
                Arguments = Request.Query["args"]
            };
            Process.Start(psi);
            return Ok();
        }

        public IActionResult QualifiedCtorWithInitializerFileName()
        {
            var psi = new System.Diagnostics.ProcessStartInfo("x")
            {
                UseShellExecute = false,
                // ruleid: csharp-process-start-command-injection
                FileName = Request.Query["exe"]
            };
            Process.Start(psi);
            return Ok();
        }

        public IActionResult QualifiedCtorWithInitializerArguments()
        {
            var psi = new System.Diagnostics.ProcessStartInfo("x")
            {
                // ruleid: csharp-process-start-command-injection
                Arguments = Request.Form["args"],
                UseShellExecute = false
            };
            Process.Start(psi);
            return Ok();
        }

        public IActionResult QualifiedInitializer()
        {
            var psi = new System.Diagnostics.ProcessStartInfo
            {
                FileName = "tool.exe",
                // ruleid: csharp-process-start-command-injection
                Arguments = Request.Query["args"]
            };
            Process.Start(psi);
            return Ok();
        }

        public IActionResult FromHeaderParameter([FromHeader(Name = "X-Args")] string args)
        {
            // ruleid: csharp-process-start-command-injection
            Process.Start("tool.exe", args);
            return Ok();
        }

        public IActionResult FromRouteParameter([FromRoute] string exe)
        {
            // ruleid: csharp-process-start-command-injection
            Process.Start(exe);
            return Ok();
        }

        public IActionResult SafeCredentialOverload(string domain)
        {
            // ok: csharp-process-start-command-injection
            Process.Start("tool.exe", Request.Form["user"], new System.Security.SecureString(), domain);
            return Ok();
        }

        public IActionResult SafeArgumentList()
        {
            var psi = new ProcessStartInfo("tool.exe");
            psi.ArgumentList.Add(Request.Query["arg"]);
            // ok: csharp-process-start-command-injection
            Process.Start(psi);
            return Ok();
        }

        public IActionResult SafeUnrelatedDto()
        {
            var u = new Upload();
            // ok: csharp-process-start-command-injection
            u.FileName = Request.Form["name"];
            // ok: csharp-process-start-command-injection
            u.Arguments = Request.Query["a"];
            return Ok();
        }

        public IActionResult SafeFormFileDtoTyped(UploadDto dto)
        {
            // ok: csharp-process-start-command-injection
            dto.FileName = Request.Form["name"];
            return Ok();
        }

        public IActionResult SafeHardCoded()
        {
            // ok: csharp-process-start-command-injection
            Process.Start("notepad.exe");
            return Ok();
        }

        public IActionResult SafeConstantArgs()
        {
            // ok: csharp-process-start-command-injection
            Process.Start("tool.exe", "--version");
            return Ok();
        }

        public IActionResult SafeInitializer()
        {
            var psi = new ProcessStartInfo
            {
                FileName = "tool.exe",
                // ok: csharp-process-start-command-injection
                Arguments = "--version"
            };
            Process.Start(psi);
            return Ok();
        }

        public IActionResult SafeAssignment()
        {
            var psi = new ProcessStartInfo("tool.exe");
            // ok: csharp-process-start-command-injection
            psi.Arguments = "--version";
            Process.Start(psi);
            return Ok();
        }

        public IActionResult SafeConstructor()
        {
            // ok: csharp-process-start-command-injection
            var psi = new ProcessStartInfo("tool.exe", "--version");
            Process.Start(psi);
            return Ok();
        }

        public IActionResult SafeUnattributedParameter(string args)
        {
            // ok: csharp-process-start-command-injection
            Process.Start("tool.exe", args);
            return Ok();
        }

        public IActionResult SafeOtherParameterAttributed([FromQuery] string name, string args)
        {
            // ok: csharp-process-start-command-injection
            Process.Start("tool.exe", args);
            return Ok();
        }

        public IActionResult SafeRequestDataElsewhere()
        {
            var psi = new ProcessStartInfo
            {
                FileName = "tool.exe",
                Arguments = "--version",
                WorkingDirectory = Request.Query["dir"]
            };
            // ok: csharp-process-start-command-injection
            Process.Start(psi);
            return Ok();
        }

        public IActionResult SafeRequestDataNotStarted()
        {
            var name = Request.Query["name"];
            // ok: csharp-process-start-command-injection
            Process.Start("tool.exe", "--fixed");
            return Ok(name);
        }
    }
}
