// Ground truth for Java call edges from javac's own attribution.
// usage: java Oracle <repo> <out.json>
import com.sun.source.tree.*;
import com.sun.source.util.*;
import javax.lang.model.element.*;
import javax.tools.*;
import java.io.*;
import java.nio.file.*;
import java.util.*;
import java.util.stream.*;

public class Oracle {
    public static void main(String[] args) throws Exception {
        Path repo = Paths.get(args[0]).toAbsolutePath().normalize();
        List<Path> files;
        try (Stream<Path> s = Files.walk(repo)) {
            files = s.filter(p -> p.toString().endsWith(".java") && !p.toString().contains("/.git/") && !p.getFileName().toString().equals("module-info.java") && !p.getFileName().toString().equals("package-info.java")).collect(Collectors.toList());
        }
        JavaCompiler compiler = ToolProvider.getSystemJavaCompiler();
        StandardJavaFileManager fm = compiler.getStandardFileManager(null, null, null);
        JavacTask task = (JavacTask) compiler.getTask(null, fm, d -> {}, List.of("-proc:none", "-XDshould-stop.at=FLOW", "-implicit:none", "-Xmaxerrs", "1"), null, fm.getJavaFileObjectsFromPaths(files));
        Iterable<? extends CompilationUnitTree> units = task.parse();
        task.analyze();
        Trees trees = Trees.instance(task);
        SourcePositions sp = trees.getSourcePositions();
        StringBuilder out = new StringBuilder("[");
        boolean[] first = {true};
        for (CompilationUnitTree cu : units) {
            String rel = repo.relativize(Paths.get(cu.getSourceFile().toUri())).toString();
            new TreePathScanner<Void, Void>() {
                void emit(Tree node, Tree nameTree, String callName) {
                    Element el = trees.getElement(getCurrentPath());
                    if (!(el instanceof ExecutableElement)) return;
                    TreePath dp = trees.getPath(el);
                    if (dp == null) return;
                    Path dfile;
                    try { dfile = Paths.get(dp.getCompilationUnit().getSourceFile().toUri()); } catch (Exception e) { return; }
                    if (!dfile.startsWith(repo)) return;
                    Tree decl = dp.getLeaf();
                    long dstart = sp.getStartPosition(dp.getCompilationUnit(), decl);
                    // use the method/class name position: scan forward from decl start to the simple name
                    String simple = el.getKind() == ElementKind.CONSTRUCTOR ? el.getEnclosingElement().getSimpleName().toString() : el.getSimpleName().toString();
                    LineMap dl = dp.getCompilationUnit().getLineMap();
                    String src;
                    try { src = dp.getCompilationUnit().getSourceFile().getCharContent(true).toString(); } catch (IOException e) { return; }
                    int idx = indexOfName(src, (int) dstart, simple, decl);
                    long dline = dl.getLineNumber(idx >= 0 ? idx : dstart);
                    long cpos = sp.getStartPosition(cu, nameTree);
                    LineMap cl = cu.getLineMap();
                    int cidx = indexOfSimple(cu, callName, (int) cpos, (int) sp.getEndPosition(cu, nameTree));
                    if (cidx < 0) return;
                    long cline = cl.getLineNumber(cidx), ccol = cl.getColumnNumber(cidx) - 1;
                    String drel = repo.relativize(dfile).toString();
                    if (!first[0]) out.append(","); first[0] = false;
                    out.append(String.format("{\"file\":\"%s\",\"line\":%d,\"col\":%d,\"callee_file\":\"%s\",\"callee_line\":%d,\"name\":\"%s\",\"kind\":\"%s\"}", esc(rel), cline, ccol, esc(drel), dline, esc(simple), el.getKind()));
                }
                int indexOfSimple(CompilationUnitTree u, String name, int start, int end) {
                    try {
                        String s = u.getSourceFile().getCharContent(true).toString();
                        int last = s.lastIndexOf(name, Math.max(start, end - 1));
                        if (last >= start && last < Math.max(end, start + 1) + name.length()) return last;
                        return s.indexOf(name, start);
                    } catch (IOException e) { return -1; }
                }
                int indexOfName(String s, int from, String name, Tree decl) {
                    // first `name(` outside comments and string literals
                    int i = from, n = s.length();
                    while (i < n) {
                        char c = s.charAt(i);
                        if (c == '/' && i + 1 < n && s.charAt(i + 1) == '/') { while (i < n && s.charAt(i) != '\n') i++; continue; }
                        if (c == '/' && i + 1 < n && s.charAt(i + 1) == '*') { int e = s.indexOf("*/", i + 2); i = e < 0 ? n : e + 2; continue; }
                        if (c == '"') { i++; while (i < n && s.charAt(i) != '"') { if (s.charAt(i) == '\\') i++; i++; } i++; continue; }
                        if (s.startsWith(name + "(", i) && (i == 0 || !Character.isJavaIdentifierPart(s.charAt(i - 1)))) return i;
                        i++;
                    }
                    return -1;
                }
                @Override public Void visitMethodInvocation(MethodInvocationTree t, Void v) {
                    ExpressionTree sel = t.getMethodSelect();
                    String nm = sel instanceof MemberSelectTree ? ((MemberSelectTree) sel).getIdentifier().toString() : sel instanceof IdentifierTree ? ((IdentifierTree) sel).getName().toString() : null;
                    if (nm != null) emit(t, sel, nm);
                    return super.visitMethodInvocation(t, v);
                }
                @Override public Void visitNewClass(NewClassTree t, Void v) {
                    ExpressionTree id = t.getIdentifier();
                    String nm = id instanceof IdentifierTree ? ((IdentifierTree) id).getName().toString() : id instanceof MemberSelectTree ? ((MemberSelectTree) id).getIdentifier().toString() : id instanceof ParameterizedTypeTree && ((ParameterizedTypeTree) id).getType() instanceof IdentifierTree ? ((IdentifierTree) ((ParameterizedTypeTree) id).getType()).getName().toString() : null;
                    if (nm != null) emit(t, id, nm);
                    return super.visitNewClass(t, v);
                }
            }.scan(cu, null);
        }
        out.append("]");
        Files.writeString(Paths.get(args[1]), out.toString());
        System.out.println("done");
    }
    static String esc(String s) { return s.replace("\\", "\\\\").replace("\"", "\\\""); }
}
