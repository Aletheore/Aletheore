fun run(request: Request) {
    val value = request.getParameter("cmd")
    Runtime.getRuntime().exec(value) // ruleid: kotlin-command-injection
}
ProcessBuilder("echo", value).start() // ok: kotlin-command-injection
