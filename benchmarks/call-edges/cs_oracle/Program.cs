// Ground truth for C# call edges from Roslyn's semantic model.
// usage: cs_oracle <repo> <out.json>
using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

var repo = Path.GetFullPath(args[0]);
var files = Directory.EnumerateFiles(repo, "*.cs", SearchOption.AllDirectories)
    .Where(p => !p.Contains("/obj/") && !p.Contains("/bin/") && !p.Contains("/.git/")).ToList();
var trees = files.Select(f => CSharpSyntaxTree.ParseText(File.ReadAllText(f), path: f)).ToList();
var refs = new List<MetadataReference>();
var tpa = (string)AppContext.GetData("TRUSTED_PLATFORM_ASSEMBLIES");
foreach (var p in tpa.Split(Path.PathSeparator)) refs.Add(MetadataReference.CreateFromFile(p));
var comp = CSharpCompilation.Create("oracle", trees, refs, new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary, allowUnsafe: true));
var results = new List<object>();
foreach (var tree in trees)
{
    var model = comp.GetSemanticModel(tree);
    var rel = Path.GetRelativePath(repo, tree.FilePath);
    foreach (var node in tree.GetRoot().DescendantNodes())
    {
        SyntaxToken nameTok;
        ISymbol sym;
        if (node is InvocationExpressionSyntax inv)
        {
            var e = inv.Expression;
            SimpleNameSyntax name = e switch { MemberAccessExpressionSyntax m => m.Name, MemberBindingExpressionSyntax b => b.Name, IdentifierNameSyntax i => i, GenericNameSyntax g => g, _ => null };
            if (name == null) continue;
            nameTok = name.Identifier;
            sym = model.GetSymbolInfo(inv).Symbol;
        }
        else if (node is ObjectCreationExpressionSyntax oc)
        {
            SimpleNameSyntax name = oc.Type switch { IdentifierNameSyntax i => i, QualifiedNameSyntax q => q.Right, GenericNameSyntax g => g, _ => null };
            if (name == null) continue;
            nameTok = name.Identifier;
            sym = model.GetSymbolInfo(oc).Symbol;
        }
        else continue;
        if (sym is not IMethodSymbol ms) continue;
        ms = ms.OriginalDefinition;
        foreach (var loc in ms.Locations)
        {
            if (!loc.IsInSource) continue;
            var dpath = loc.SourceTree.FilePath;
            if (!dpath.StartsWith(repo + "/")) continue;
            var cpos = nameTok.GetLocation().GetLineSpan().StartLinePosition;
            var dpos = loc.GetLineSpan().StartLinePosition;
            results.Add(new { file = rel, line = cpos.Line + 1, col = cpos.Character, callee_file = Path.GetRelativePath(repo, dpath), callee_line = dpos.Line + 1, name = ms.Name, kind = ms.MethodKind.ToString() });
        }
    }
}
File.WriteAllText(args[1], JsonSerializer.Serialize(results));
Console.WriteLine($"{results.Count} in-repo call edges");
