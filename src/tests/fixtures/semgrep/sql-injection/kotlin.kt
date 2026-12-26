// ruleid-next-line: sql-injection-kotlin-hint
statement.executeQuery("SELECT * FROM accounts WHERE name = '" + request.getParameter("name") + "'")
// ok: sql-injection-kotlin-hint
statement.executeQuery("SELECT * FROM accounts WHERE name = ?")
val name = request.getParameter("name")
val sql = "SELECT * FROM accounts WHERE name = '$name'"
// ruleid-next-line: sql-injection-kotlin-hint
statement.execute(sql)
val headerQuery = "SELECT * FROM accounts WHERE name = '" + request.getHeader("X-Account") + "'"
// ruleid-next-line: sql-injection-kotlin-hint
connection.prepareStatement(headerQuery)
val safeId = request.getParameter("id")!!.toInt()
// ok: sql-injection-kotlin-hint
statement.executeQuery("SELECT * FROM accounts WHERE id = $safeId")

class SpringRequestPartController {
    fun find(@RequestPart("name") accountName: String) {
        val sql = "SELECT * FROM accounts WHERE name = '$accountName'"
        // ruleid-next-line: sql-injection-kotlin-hint
        jdbc.query(sql, accountMapper)
    }
}
