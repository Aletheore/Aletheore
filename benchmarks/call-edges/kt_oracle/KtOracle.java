// Ground truth for Kotlin call edges from the Kotlin compiler's own resolution (K1 analyzer, BindingContext).
// Written in Java so the compiler's deprecated-as-error K1 entry points can be called without suppressions.
// usage: java -cp <kotlin-compiler.jar:...:/tmp/kt_oracle> KtOracle <repo> <out.json> [extra classpath jars...]
import com.intellij.openapi.util.Disposer;
import com.intellij.openapi.editor.Document;
import com.intellij.psi.PsiElement;
import com.intellij.psi.PsiNameIdentifierOwner;
import org.jetbrains.kotlin.analyzer.AnalysisResult;
import org.jetbrains.kotlin.cli.common.CLIConfigurationKeys;
import org.jetbrains.kotlin.cli.common.config.ContentRootsKt;
import org.jetbrains.kotlin.cli.common.messages.MessageCollector;
import org.jetbrains.kotlin.cli.jvm.compiler.EnvironmentConfigFiles;
import org.jetbrains.kotlin.cli.jvm.compiler.KotlinCoreEnvironment;
import org.jetbrains.kotlin.cli.jvm.compiler.NoScopeRecordCliBindingTrace;
import org.jetbrains.kotlin.cli.jvm.compiler.TopDownAnalyzerFacadeForJVM;
import org.jetbrains.kotlin.cli.jvm.config.JvmContentRootsKt;
import org.jetbrains.kotlin.config.CommonConfigurationKeys;
import org.jetbrains.kotlin.config.CompilerConfiguration;
import org.jetbrains.kotlin.descriptors.CallableDescriptor;
import org.jetbrains.kotlin.psi.*;
import org.jetbrains.kotlin.resolve.BindingContext;
import org.jetbrains.kotlin.resolve.DescriptorToSourceUtils;
import org.jetbrains.kotlin.resolve.calls.util.CallUtilKt;
import org.jetbrains.kotlin.resolve.calls.model.ResolvedCall;
import java.io.File;
import java.nio.file.*;
import java.util.*;
import java.util.stream.*;

public class KtOracle {
    static Path repo;
    static String rel(String f) {
        try {
            Path p = Paths.get(f).toRealPath();
            return p.startsWith(repo) ? repo.relativize(p).toString() : null;
        } catch (Exception e) { return null; }
    }
    public static void main(String[] args) throws Exception {
        repo = Paths.get(args[0]).toRealPath();
        List<File> libs = new ArrayList<>();
        for (int i = 2; i < args.length; i++) libs.add(new File(args[i]));
        Set<String> skip = Set.of("build", ".git", "node_modules", "out", "target", ".gradle");
        List<Path> kt;
        try (Stream<Path> s = Files.walk(repo)) {
            kt = s.filter(p -> p.toString().endsWith(".kt") && StreamSupport.stream(repo.relativize(p).spliterator(), false).noneMatch(x -> skip.contains(x.toString()))).collect(Collectors.toList());
        }
        CompilerConfiguration conf = new CompilerConfiguration();
        conf.put(CommonConfigurationKeys.MODULE_NAME, "oracle");
        conf.put(CommonConfigurationKeys.MESSAGE_COLLECTOR_KEY, MessageCollector.Companion.getNONE());
        org.jetbrains.kotlin.cli.FrontendConfigurationKeysKt.setExtensionsStorage(conf, new org.jetbrains.kotlin.compiler.plugin.CompilerPluginRegistrar.ExtensionStorage());
        JvmContentRootsKt.addJvmClasspathRoots(conf, libs);
        JvmContentRootsKt.configureJdkClasspathRoots(conf);
        for (Path p : kt) ContentRootsKt.addKotlinSourceRoot(conf, p.toString(), false, null);
        KotlinCoreEnvironment env = KotlinCoreEnvironment.createForProduction(Disposer.newDisposable(), conf, EnvironmentConfigFiles.JVM_CONFIG_FILES);
        List<KtFile> sources = env.getSourceFiles();
        NoScopeRecordCliBindingTrace trace = new NoScopeRecordCliBindingTrace(env.getProject());
        AnalysisResult result = TopDownAnalyzerFacadeForJVM.analyzeFilesWithJavaIntegration(env.getProject(), sources, trace, conf, env::createPackagePartProvider);
        BindingContext bc = result.getBindingContext();
        StringBuilder out = new StringBuilder("[");
        boolean[] first = {true};
        for (KtFile file : sources) {
            String frel = rel(file.getVirtualFilePath());
            if (frel == null) continue;
            Document doc = file.getViewProvider().getDocument();
            if (doc == null) continue;
            file.accept(new KtTreeVisitorVoid() {
                @Override public void visitCallExpression(KtCallExpression expression) {
                    super.visitCallExpression(expression);
                    KtExpression nameNode = expression.getCalleeExpression();
                    if (nameNode == null) return;
                    ResolvedCall<?> rc = CallUtilKt.getResolvedCall(expression, bc);
                    if (rc == null) return;
                    CallableDescriptor desc = rc.getResultingDescriptor().getOriginal();
                    PsiElement decl = DescriptorToSourceUtils.descriptorToDeclaration(desc);
                    if (decl == null || decl.getContainingFile() == null || decl.getContainingFile().getVirtualFile() == null) return;
                    String drel = rel(decl.getContainingFile().getVirtualFile().getPath());
                    if (drel == null) return;
                    PsiElement nameEl = decl instanceof PsiNameIdentifierOwner && ((PsiNameIdentifierOwner) decl).getNameIdentifier() != null ? ((PsiNameIdentifierOwner) decl).getNameIdentifier() : decl;
                    Document ddoc = decl.getContainingFile().getViewProvider().getDocument();
                    if (ddoc == null) return;
                    int dline = ddoc.getLineNumber(nameEl.getTextOffset()) + 1;
                    int off = nameNode.getTextRange().getStartOffset();
                    int line = doc.getLineNumber(off);
                    int col = off - doc.getLineStartOffset(line);
                    if (!first[0]) out.append(","); first[0] = false;
                    out.append("{\"file\":\"" + frel.replace("\\", "\\\\") + "\",\"line\":" + (line + 1) + ",\"col\":" + col + ",\"targets\":[[\"" + drel.replace("\\", "\\\\") + "\"," + dline + ",\"function\"]]}");
                }
            });
        }
        out.append("]");
        Files.writeString(Paths.get(args[1]), out.toString());
        System.out.println("done");
    }
}
