// ruleid-next-line: sql-injection-cpp-hint
sqlite3_exec(db, argv[1], 0, 0, 0);
// ok: sql-injection-cpp-hint
sqlite3_exec(db, "SELECT * FROM accounts WHERE name = ?", callback, 0, 0);
// ruleid-next-line: sql-injection-cpp-hint
sqlite3_prepare_v2(db, argv[1], -1, &statement, nullptr);
// ok: sql-injection-cpp-hint
sqlite3_prepare_v2(db, "SELECT * FROM accounts WHERE name = ?", -1, &statement, nullptr);
sqlite3_bind_text(statement, 1, argv[1], -1, SQLITE_TRANSIENT);
std::string query = std::string("SELECT * FROM accounts WHERE name = '") + argv[1] + "'";
// ruleid-next-line: sql-injection-cpp-hint
PQexec(connection, query.c_str());
// ok: sql-injection-cpp-hint
PQexecParams(connection, "SELECT * FROM accounts WHERE name = $1", 1, nullptr, argv, nullptr, nullptr, 0);
// ruleid-next-line: sql-injection-cpp-hint
mysql_real_query(connection, std::getenv("ACCOUNT_QUERY"), query_length);
const char *name = argv[1];
std::string query = std::string("SELECT * FROM accounts WHERE name = '") + name + "'";
// ruleid-next-line: sql-injection-cpp-hint
sqlite3_exec(db, query.c_str(), callback, 0, 0);
int safe_id = std::stoi(argv[1]);
std::string safe_query = "SELECT * FROM accounts WHERE id = " + std::to_string(safe_id);
// ok: sql-injection-cpp-hint
PQexec(connection, safe_query.c_str());
std::string web_name = req.url_params.get("name");
std::string web_query = "SELECT * FROM accounts WHERE name = '" + web_name + "'";
// ruleid-next-line: sql-injection-cpp-hint
PQexec(connection, web_query.c_str());
sqlite3_prepare_v2(db, "SELECT * FROM accounts WHERE name = ?", -1, &statement, nullptr);
sqlite3_bind_text(statement, 1, req.url_params.get("name"), -1, SQLITE_TRANSIENT);
// ok: sql-injection-cpp-hint
sqlite3_step(statement);
char input[256];
std::cin.getline(input, sizeof(input));
std::string input_query = std::string("SELECT * FROM accounts WHERE name = '") + input + "'";
// ruleid-next-line: sql-injection-cpp-hint
sqlite3_exec(db, input_query.c_str(), callback, 0, 0);
std::string line_input;
std::getline(std::cin, line_input);
std::string line_query = std::string("SELECT * FROM accounts WHERE name = '") + line_input + "'";
// ruleid-next-line: sql-injection-cpp-hint
sqlite3_exec(db, line_query.c_str(), callback, 0, 0);
