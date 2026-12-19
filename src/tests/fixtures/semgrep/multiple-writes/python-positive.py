# ruleid-next-line: python-multiple-writes-without-transaction
def handle_update(request):
    db.insert(first)
    db.update(second)
