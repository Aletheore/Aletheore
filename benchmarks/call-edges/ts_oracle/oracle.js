// Ground truth for TS/JS call edges from the TypeScript checker.
// usage: node oracle.js <repo> <out.json>
const ts = require("typescript");
const fs = require("fs");
const path = require("path");

const repo = path.resolve(process.argv[2]);
const SKIP = new Set(["node_modules", "dist", "build", "out", ".git", "coverage", "vendor", ".next", "docs", "website", "benchmarks", "bench"]);
const EXT = /\.(ts|tsx|js|jsx|mjs|cjs|mts|cts)$/;
const files = [];
(function walk(dir) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    if (e.isDirectory()) { if (!SKIP.has(e.name) && !e.name.startsWith(".")) walk(path.join(dir, e.name)); }
    else if (EXT.test(e.name) && !/\.d\.(ts|mts|cts)$/.test(e.name)) files.push(path.join(dir, e.name));
  }
})(repo);

let options = { allowJs: true, checkJs: false, noEmit: true, skipLibCheck: true, target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext, moduleResolution: ts.ModuleResolutionKind.Bundler, jsx: ts.JsxEmit.Preserve, esModuleInterop: true, resolveJsonModule: true };
const cfgPath = path.join(repo, "tsconfig.json");
if (fs.existsSync(cfgPath)) {
  const cfg = ts.readConfigFile(cfgPath, ts.sys.readFile);
  const parsed = ts.parseJsonConfigFileContent(cfg.config || {}, ts.sys, repo);
  options = { ...options, ...parsed.options, noEmit: true, allowJs: true, skipLibCheck: true };
  delete options.composite; delete options.incremental; delete options.tsBuildInfoFile; delete options.declaration; delete options.declarationMap; delete options.outDir; delete options.rootDir;
}
const program = ts.createProgram(files, options);
const checker = program.getTypeChecker();
const inRepo = (f) => f.startsWith(repo + path.sep) && !f.includes(path.sep + "node_modules" + path.sep) && !/\.d\.(ts|mts|cts)$/.test(f);

function nameNode(decl) { return decl.name || decl; }
function isFunctionish(decl) {
  if (ts.isFunctionDeclaration(decl) || ts.isMethodDeclaration(decl) || ts.isMethodSignature(decl) || ts.isConstructorDeclaration(decl) || ts.isClassDeclaration(decl) || ts.isFunctionExpression(decl)) return true;
  if (ts.isGetAccessor && (ts.isGetAccessorDeclaration(decl) || ts.isSetAccessorDeclaration(decl))) return false;
  if (ts.isVariableDeclaration(decl) && decl.initializer && (ts.isArrowFunction(decl.initializer) || ts.isFunctionExpression(decl.initializer))) return true;
  if (ts.isPropertyDeclaration(decl) && decl.initializer && (ts.isArrowFunction(decl.initializer) || ts.isFunctionExpression(decl.initializer))) return true;
  if (ts.isPropertyAssignment(decl) && decl.initializer && (ts.isArrowFunction(decl.initializer) || ts.isFunctionExpression(decl.initializer))) return true;
  if (ts.isPropertySignature(decl) || ts.isCallSignatureDeclaration(decl)) return false;
  return false;
}
const out = [];
for (const sf of program.getSourceFiles()) {
  if (!inRepo(sf.fileName)) continue;
  const rel = path.relative(repo, sf.fileName);
  (function visit(node) {
    if (ts.isCallExpression(node) || ts.isNewExpression(node)) {
      let expr = node.expression;
      while (ts.isParenthesizedExpression(expr) || ts.isNonNullExpression(expr)) expr = expr.expression;
      let nameN = ts.isPropertyAccessExpression(expr) ? expr.name : ts.isIdentifier(expr) ? expr : null;
      if (nameN) {
        let sym = checker.getSymbolAtLocation(nameN);
        if (sym && sym.flags & ts.SymbolFlags.Alias) { try { sym = checker.getAliasedSymbol(sym); } catch (e) {} }
        const targets = [];
        if (sym && sym.declarations) {
          for (const d of sym.declarations) {
            const df = d.getSourceFile().fileName;
            if (!inRepo(df) || !isFunctionish(d)) continue;
            const nn = nameNode(d);
            const pos = d.getSourceFile().getLineAndCharacterOfPosition(nn.getStart());
            targets.push([path.relative(repo, df), pos.line + 1, ts.isClassDeclaration(d) ? "class" : "function", nn.getText ? nn.getText() : ""]);
            if (ts.isClassDeclaration(d) && ts.isNewExpression(node)) {
              for (const m of d.members) if (ts.isConstructorDeclaration(m)) { const p = d.getSourceFile().getLineAndCharacterOfPosition(m.getStart()); targets.push([path.relative(repo, df), p.line + 1, "ctor", "constructor"]); }
            }
          }
        }
        const p = sf.getLineAndCharacterOfPosition(nameN.getStart());
        out.push({ file: rel, line: p.line + 1, col: p.character, targets });
      }
    }
    ts.forEachChild(node, visit);
  })(sf);
}
fs.writeFileSync(process.argv[3], JSON.stringify(out));
console.log(out.length, "call sites;", out.filter((o) => o.targets.length).length, "resolve in-repo");
