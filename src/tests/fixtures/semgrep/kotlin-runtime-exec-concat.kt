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
