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
const char *web_name = MHD_lookup_connection_value(connection, MHD_GET_ARGUMENT_KIND, "name");
char web_query[256];
// ruleid-next-line: sql-injection-c-hint
snprintf(web_query, sizeof(web_query), "SELECT * FROM accounts WHERE name = '%s'", web_name);
sqlite3_exec(db, web_query, callback, 0, 0);
sqlite3_prepare_v2(db, "SELECT * FROM accounts WHERE name = ?", -1, &statement, 0);
sqlite3_bind_text(statement, 1, web_name, -1, SQLITE_TRANSIENT);
// ok: sql-injection-c-hint
sqlite3_step(statement);
int safe_id = atoi(argv[1]);
snprintf(query, sizeof(query), "SELECT * FROM accounts WHERE id = %d", safe_id);
// ok: sql-injection-c-hint
sqlite3_exec(db, query, callback, 0, 0);

char typed_id[64];
fgets(typed_id, sizeof(typed_id), stdin);
// ruleid-next-line: sql-injection-c-hint
snprintf(query, sizeof(query), "SELECT * FROM accounts WHERE name = '%s'", typed_id);
sqlite3_exec(db, query, callback, 0, 0);

char escaped_id[128];
mysql_real_escape_string(connection, escaped_id, argv[1], strlen(argv[1]));
snprintf(query, sizeof(query), "SELECT * FROM accounts WHERE name = '%s'", escaped_id);
// ok: sql-injection-c-hint
mysql_query(connection, query);
