# ruleid-next-line: sql-injection-python-hint
db.execute("SELECT * FROM accounts WHERE name = '" + request.args.get("name") + "'")
# ruleid-next-line: sql-injection-python-hint
db.execute("SELECT * FROM accounts WHERE name = '" + request.values["name"] + "'")
# ok: sql-injection-python-hint
db.execute("SELECT * FROM accounts WHERE name = ?", (request.args.get("name"),))
# FastAPI request models expose the same untrusted sources through query/path params.
async def fastapi_query(request):
    query = "SELECT * FROM users WHERE name = '" + request.query_params.get("name") + "'"
    # ruleid-next-line: sql-injection-python-hint
    await db.execute(query)
    # ok: sql-injection-python-hint
    await db.execute("SELECT * FROM users WHERE name = ?", (request.path_params.get("name"),))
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
# Numeric parsing converts untrusted text to a primitive numeric value.
safe_id = int(request.args.get("id"))
safe_query = "SELECT * FROM accounts WHERE id = " + str(safe_id)
# ok: sql-injection-python-hint
db.execute(safe_query)

# Decimal conversion preserves only numeric syntax, like int/float.
import decimal
safe_decimal = decimal.Decimal(request.args.get("amount"))
safe_decimal_query = "SELECT * FROM invoices WHERE amount = " + str(safe_decimal)
# ok: sql-injection-python-hint
db.execute(safe_decimal_query)

class Decimal:
    def __init__(self, raw):
        self.raw = raw
    def __str__(self):
        return self.raw

unsafe_custom_decimal = "SELECT * FROM invoices WHERE note = '" + str(Decimal(request.args.get("note"))) + "'"
# ruleid-next-line: sql-injection-python-hint
db.execute(unsafe_custom_decimal)

def drf_lookup(request):
    query = "SELECT * FROM accounts WHERE name = '" + request.data.get("name") + "'"
    # ruleid-next-line: sql-injection-python-hint
    db.execute(query)
    # ok: sql-injection-python-hint
    db.execute("SELECT * FROM accounts WHERE name = ?", (request.data.get("name"),))

def flask_json_lookup(request):
    payload = request.get_json()
    query = "SELECT * FROM accounts WHERE name = '" + payload["name"] + "'"
    # ruleid-next-line: sql-injection-python-hint
    db.execute(query)
    # ok: sql-injection-python-hint
    db.execute("SELECT * FROM accounts WHERE name = ?", (payload["name"],))
