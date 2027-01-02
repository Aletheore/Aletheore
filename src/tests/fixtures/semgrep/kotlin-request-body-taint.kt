import io.ktor.server.application.ApplicationCall
import org.springframework.web.bind.annotation.RequestBody
import java.io.FileInputStream
import java.net.URL
import java.sql.Statement

suspend fun ktorBody(
    call: ApplicationCall,
    statement: Statement,
    response: Response,
    logger: Logger,
) {
    val input = call.receiveText()
    val query = "SELECT * FROM accounts WHERE name = '$input'"
    // ruleid-next-line: sql-injection-kotlin-hint
    statement.execute(query)
    // ruleid-next-line: ssrf-kotlin-hint
    URL(input).openStream()
    // ruleid-next-line: path-traversal-kotlin-hint
    FileInputStream(input)
    // ruleid-next-line: header-log-injection-kotlin-hint
    response.setHeader("X-Name", input)
    // ruleid-next-line: header-log-injection-kotlin-hint
    logger.info(input)

    // ok: sql-injection-kotlin-hint
    statement.executeQuery("SELECT * FROM accounts WHERE name = ?")
    // ok: ssrf-kotlin-hint
    URL("https://api.example.test/status").openStream()
    // ok: path-traversal-kotlin-hint
    FileInputStream("/srv/data/report.txt")
    // ok: header-log-injection-kotlin-hint
    response.setHeader("X-Name", "fixed")
    // ok: header-log-injection-kotlin-hint
    logger.info("fixed")
}

class SpringRequestSinks(
    private val statement: Statement,
    private val response: Response,
) {
    fun body(@RequestBody target: String) {
        val query = "SELECT * FROM accounts WHERE name = '$target'"
        // ruleid-next-line: sql-injection-kotlin-hint
        statement.execute(query)
        // ruleid-next-line: ssrf-kotlin-hint
        URL(target).openStream()
        // ruleid-next-line: path-traversal-kotlin-hint
        FileInputStream(target)
        // ruleid-next-line: header-log-injection-kotlin-hint
        response.setHeader("X-Name", target)

        // ok: sql-injection-kotlin-hint
        statement.executeQuery("SELECT * FROM accounts WHERE name = ?")
        // ok: ssrf-kotlin-hint
        URL("https://api.example.test/status").openStream()
        // ok: path-traversal-kotlin-hint
        FileInputStream("/srv/data/report.txt")
        // ok: header-log-injection-kotlin-hint
        response.setHeader("X-Name", "fixed")
    }
}
