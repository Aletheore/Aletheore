user = db.execute("SELECT * FROM user WHERE id = ?", (user_id,)).fetchone()  # ok: sql-select-without-limit
