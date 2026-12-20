import io.ktor.server.application.ApplicationCall
import org.springframework.web.bind.annotation.RequestBody
import org.springframework.web.bind.annotation.RequestParam

suspend fun ktorTextBody(call: ApplicationCall) {
    val command = call.receiveText()
    // ruleid-next-line: kotlin-command-injection
    Runtime.getRuntime().exec(command)

    // ok: kotlin-command-injection
    Runtime.getRuntime().exec("echo fixed")
}

suspend fun ktorFormBody(call: ApplicationCall) {
    val command = call.receiveParameters()["command"]
    // ruleid-next-line: kotlin-command-injection
    ProcessBuilder(command).start()

    // ok: kotlin-command-injection
    ProcessBuilder("echo", "fixed").start()
}

suspend fun ktorTypedBody(call: ApplicationCall) {
    val command = call.receive<String>()
    // ruleid-next-line: kotlin-command-injection
    ProcessBuilder(command).start()
}

class SpringCommands {
    fun body(@RequestBody command: String) {
        // ruleid-next-line: kotlin-command-injection
        Runtime.getRuntime().exec(command)
    }

    fun qualifiedBody(@org.springframework.web.bind.annotation.RequestBody command: String) {
        // ruleid-next-line: kotlin-command-injection
        Runtime.getRuntime().exec(command)
    }

    fun query(@RequestParam command: String) {
        // ruleid-next-line: kotlin-command-injection
        ProcessBuilder(command).start()
    }

    fun numeric(@RequestParam count: String) {
        val safeCount = count.toInt()
        // ok: kotlin-command-injection
        Runtime.getRuntime().exec("echo $safeCount")
    }

    fun environment() {
        // ruleid-next-line: kotlin-command-injection
        ProcessBuilder(System.getenv("COMMAND")).start()
        // ruleid-next-line: kotlin-command-injection
        Runtime.getRuntime().exec(System.getProperty("command"))
    }
}
