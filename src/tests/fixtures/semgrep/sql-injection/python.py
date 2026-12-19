# ruleid-next-line: sql-injection-python-hint
db.execute("SELECT * FROM accounts WHERE name = '" + request.args.get("name") + "'")
# ok: sql-injection-python-hint
db.execute("SELECT * FROM accounts WHERE name = ?", (request.args.get("name"),))
name = request.form.get("name")
query = "SELECT * FROM accounts WHERE name = '{}'".format(name)
# ruleid-next-line: sql-injection-python-hint
db.execute(query)
# SQL-looking text in application source is covered by language-specific taint rules,
# never by the SQL-file-only procedural rule.
documentation_example = "EXECUTE IMMEDIATE 'SELECT * FROM users WHERE name = ' || p_name;"

script = "SELECT * FROM users WHERE name = '" + request.args.get("name") + "'"
# ruleid-next-line: sql-injection-python-hint
db.executescript(script)
# ok: sql-injection-python-hint
db.executescript("SELECT * FROM users WHERE name = ?")
query = "SELECT * FROM accounts WHERE name = '" + request.GET.get("name") + "'"
# ruleid-next-line: sql-injection-python-hint
session.execute(query)
