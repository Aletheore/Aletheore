# ruleid-next-line: sql-injection-ruby-hint
db.execute("SELECT * FROM accounts WHERE name = '" + params[:name] + "'")
# ok: sql-injection-ruby-hint
db.execute("SELECT * FROM accounts WHERE name = ?", [params[:name]])
name = params[:name]
query = "SELECT * FROM accounts WHERE name = '#{name}'"
# ruleid-next-line: sql-injection-ruby-hint
db.find_by_sql(query)
