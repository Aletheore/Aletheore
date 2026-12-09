package fixtures.semgrep

fun unsafeRuntimeConcat(input: String) {
    // ruleid: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec("echo " + input)
}

fun unsafeRuntimeTemplate(input: String) {
    // ruleid: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec("echo $input")
}

fun unsafeShellProcessBuilder(command: String) {
    // ruleid: kotlin-runtime-exec-concat
    ProcessBuilder("sh", "-c", command).start()
}

fun safeRuntimeConstant() {
    // ok: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec("echo fixed")
}

fun safeRuntimeArgumentList(argument: String) {
    // ok: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec(arrayOf("echo", argument))
}

fun safeShellProcessBuilderLiteral() {
    // ok: kotlin-runtime-exec-concat
    ProcessBuilder("sh", "-c", "echo fixed").start()
}

fun safeProcessBuilderWithoutShell(argument: String) {
    // ok: kotlin-runtime-exec-concat
    ProcessBuilder("echo", argument).start()
}

// Fixed commands (#1523): nothing in them comes from a variable.
fun safeRuntimeLiteralConcat() {
    // ok: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec("ls " + "-la")
}

fun safeRuntimeThreeLiterals() {
    // ok: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec("ls " + "-la " + "/tmp")
}

fun safeRuntimeDollarBeforeDigit() {
    // ok: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec("echo a$5b")
}

fun safeRuntimeEscapedDollar() {
    // ok: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec("echo \$HOME")
}

fun safeRuntimeLiteralDollarIdiom() {
    // ok: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec("echo ${'$'}HOME")
}

fun safeRuntimeRawString() {
    // ok: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec("""echo fixed""")
}

fun safeShellProcessBuilderLiteralConcat() {
    // ok: kotlin-runtime-exec-concat
    ProcessBuilder("sh", "-c", "echo " + "fixed").start()
}

fun safeRuntimeParenthesizedLiterals() {
    // ok: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec(("ls ") + ("-la"))
}

fun safeShellProcessBuilderParenthesizedLiterals() {
    // ok: kotlin-runtime-exec-concat
    ProcessBuilder("sh", "-c", ("echo ") + ("fixed")).start()
}

fun safeShellProcessBuilderParenthesizedChain() {
    // ok: kotlin-runtime-exec-concat
    ProcessBuilder("sh", "-c", ("echo " + "fixed") + " again").start()
}

fun safeShellProcessBuilderDollarBeforeDigit() {
    // ok: kotlin-runtime-exec-concat
    ProcessBuilder("sh", "-c", "echo a$5b").start()
}

fun safeShellProcessBuilderEscapedDollar() {
    // ok: kotlin-runtime-exec-concat
    ProcessBuilder("sh", "-c", "echo \$HOME").start()
}

fun safeShellProcessBuilderLiteralDollarIdiom() {
    // ok: kotlin-runtime-exec-concat
    ProcessBuilder("sh", "-c", "echo ${'$'}HOME").start()
}

fun safeShellProcessBuilderRawString() {
    // ok: kotlin-runtime-exec-concat
    ProcessBuilder("sh", "-c", """echo fixed""").start()
}

fun safeShellArrayLiteral() {
    // ok: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec(arrayOf("sh", "-c", "echo fixed"))
}

fun safeShellListLiteral() {
    // ok: kotlin-runtime-exec-concat
    ProcessBuilder(listOf("sh", "-c", "echo fixed"))
}

fun safeListWithoutShell(argument: String) {
    // ok: kotlin-runtime-exec-concat
    ProcessBuilder(listOf("echo", argument))
}

fun safeArrayOfAnotherProgram(argument: String) {
    // ok: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec(arrayOf("cmd", "/c", argument))
}

fun safeShellWithoutDashC(argument: String) {
    // ok: kotlin-runtime-exec-concat
    ProcessBuilder("sh", "-x", argument).start()
}

fun safeAliasedRuntimeLiteral() {
    val runtime = Runtime.getRuntime()
    // ok: kotlin-runtime-exec-concat
    runtime.exec("ls -la")
}

fun safeExecOnAnotherType(input: String) {
    val other = Other()
    // ok: kotlin-runtime-exec-concat
    other.exec("sh -c " + input)
}

fun safeNamedArgumentLiteral() {
    // ok: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec(command = "ls -la")
}

fun safeValOfLiterals() {
    val fixed = "ls " + "-la"
    // ok: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec(fixed)
}

fun safePlainVariable(command: String) {
    // ok: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec(command)
}

// A `var` is not followed: it may have been assigned again.
fun safeVarAssignedAgain(input: String) {
    var command = "sh -c " + input
    command = "ls"
    // ok: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec(command)
}

// Shapes the rule missed (#1523).
fun unsafeShellArray(input: String) {
    // ruleid: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec(arrayOf("sh", "-c", input))
}

fun unsafeBashProcessBuilder(input: String) {
    // ruleid: kotlin-runtime-exec-concat
    ProcessBuilder("bash", "-c", input).start()
}

fun unsafeBinShProcessBuilder(input: String) {
    // ruleid: kotlin-runtime-exec-concat
    ProcessBuilder("/bin/sh", "-c", input).start()
}

fun unsafeBinBashProcessBuilder(input: String) {
    // ruleid: kotlin-runtime-exec-concat
    ProcessBuilder("/bin/bash", "-c", input).start()
}

fun unsafeShellList(input: String) {
    // ruleid: kotlin-runtime-exec-concat
    ProcessBuilder(listOf("sh", "-c", input))
}

fun unsafeAliasedRuntime(input: String) {
    val runtime = Runtime.getRuntime()
    // ruleid: kotlin-runtime-exec-concat
    runtime.exec("sh -c " + input)
}

fun unsafeRuntimeParameter(runtime: Runtime, input: String) {
    // ruleid: kotlin-runtime-exec-concat
    runtime.exec("sh -c " + input)
}

fun unsafeAliasedRuntimeShellArray(input: String) {
    val runtime = Runtime.getRuntime()
    // ruleid: kotlin-runtime-exec-concat
    runtime.exec(arrayOf("sh", "-c", input))
}

fun unsafeNamedArgument(input: String) {
    // ruleid: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec(command = "sh -c " + input)
}

fun unsafeValBuiltFirst(input: String) {
    val command = "sh -c " + input
    // ruleid: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec(command)
}

fun unsafeValTemplateBuiltFirst(input: String) {
    val command = "sh -c $input"
    // ruleid: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec(command)
}

// One finding each, though two parts of the rule apply.
fun unsafeShellArrayWithConcat(input: String) {
    // ruleid: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec(arrayOf("sh", "-c", "echo " + input))
}

fun unsafeShellArrayWithTemplate(input: String) {
    // ruleid: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec(arrayOf("bash", "-c", "echo $input"))
}

fun unsafeLiteralsThenVariable(input: String) {
    // ruleid: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec("ls " + "-la " + input)
}

fun unsafeLiteralDollarThenTemplate(input: String) {
    // ruleid: kotlin-runtime-exec-concat
    Runtime.getRuntime().exec("echo ${'$'}HOME and $input")
}

fun unsafeShellProcessBuilderParenthesizedVariable(input: String) {
    // ruleid: kotlin-runtime-exec-concat
    ProcessBuilder("sh", "-c", ("echo ") + (input)).start()
}

fun unsafeShellProcessBuilderConcatOverTwoLines(input: String) {
    // ruleid: kotlin-runtime-exec-concat
    ProcessBuilder("sh", "-c", "echo " +
        input).start()
}
