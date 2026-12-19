// ruleid-next-line: sql-injection-c-hint
sqlite3_exec(db, argv[1], 0, 0, 0);
// ok: sql-injection-c-hint
sqlite3_exec(db, "SELECT * FROM accounts WHERE name = ?", callback, 0, 0);
// ruleid-next-line: sql-injection-c-hint
sqlite3_prepare_v2(db, argv[1], -1, &statement, 0);
// ok: sql-injection-c-hint
sqlite3_prepare_v2(db, "SELECT * FROM accounts WHERE name = ?", -1, &statement, 0);
sqlite3_bind_text(statement, 1, argv[1], -1, SQLITE_TRANSIENT);
// ruleid-next-line: sql-injection-c-hint
mysql_real_query(connection, getenv("ACCOUNT_QUERY"), query_length);
const char *name = argv[1];
char query[256];
// ruleid-next-line: sql-injection-c-hint
snprintf(query, sizeof(query), "SELECT * FROM accounts WHERE name = '%s'", name);
sqlite3_exec(db, query, callback, 0, 0);
int safe_id = atoi(argv[1]);
snprintf(query, sizeof(query), "SELECT * FROM accounts WHERE id = %d", safe_id);
// ok: sql-injection-c-hint
sqlite3_exec(db, query, callback, 0, 0);
