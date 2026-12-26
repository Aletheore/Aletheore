rows = db.execute('select * from child where parent_id in (?)', [parent_ids])
for item in items:
    consume(rows)
