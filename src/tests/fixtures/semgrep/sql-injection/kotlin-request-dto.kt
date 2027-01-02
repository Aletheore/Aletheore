import org.springframework.web.bind.annotation.RequestBody
import java.sql.Connection

data class SearchRequest(val name: String)

class SpringTypedBodySql(private val connection: Connection) {
    fun unsafe(@RequestBody request: SearchRequest) {
        val query = "SELECT * FROM accounts WHERE name = '" + request.name + "'"
        // ruleid-next-line: sql-injection-kotlin-hint
        connection.prepareStatement(query)
    }

    fun safe(@RequestBody request: SearchRequest) {
        val prepared = connection.prepareStatement("SELECT * FROM accounts WHERE name = ?")
        prepared.setString(1, request.name)
        // ok: sql-injection-kotlin-hint
        prepared.executeQuery()
    }
}
