// ruleid-next-line: sql-injection-swift-hint
let name = CommandLine.arguments[1]; db.query("SELECT * FROM accounts WHERE name = '\(name)'")
// ok: sql-injection-swift-hint
db.query("SELECT * FROM accounts WHERE name = ?", [CommandLine.arguments[1]])
let name = CommandLine.arguments[1]
let sql = "SELECT * FROM accounts WHERE name = '\(name)'"
// ruleid-next-line: sql-injection-swift-hint
db.execute(sql)
let safeId = Int(CommandLine.arguments[1])!
// ok: sql-injection-swift-hint
db.query("SELECT * FROM accounts WHERE id = \(safeId)")
