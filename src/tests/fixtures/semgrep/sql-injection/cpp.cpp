// ruleid-next-line: sql-injection-cpp-hint
sqlite3_exec(db, argv[1], 0, 0, 0);
// ok: sql-injection-cpp-hint
sqlite3_exec(db, "SELECT * FROM accounts WHERE name = ?", callback, 0, 0);
const char *name = argv[1];
std::string query = std::string("SELECT * FROM accounts WHERE name = '") + name + "'";
// ruleid-next-line: sql-injection-cpp-hint
sqlite3_exec(db, query.c_str(), callback, 0, 0);
