for item in items:
    # ruleid-next-line: python-database-query-in-loop
    db.execute('select * from child where parent_id = ?', [item.id])
