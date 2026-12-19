fun run(request: Request) {
    val value = request.getParameter("cmd")
    Runtime.getRuntime().exec(value) // ruleid: kotlin-command-injection
}
ProcessBuilder("echo", value).start() // ok: kotlin-command-injection
val safeCount = request.getParameter("count")!!.toInt()
// ok: kotlin-command-injection
Runtime.getRuntime().exec("echo " + safeCount)
