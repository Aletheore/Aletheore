// ruleid-next-line: sql-injection-c-hint
sqlite3_exec(db, argv[1], 0, 0, 0);
// ok: sql-injection-c-hint
sqlite3_exec(db, "SELECT * FROM accounts WHERE name = ?", callback, 0, 0);
const char *name = argv[1];
char query[256];
// ruleid-next-line: sql-injection-c-hint
snprintf(query, sizeof(query), "SELECT * FROM accounts WHERE name = '%s'", name);
sqlite3_exec(db, query, callback, 0, 0);
