# ruleid-next-line: multiple-writes-without-transaction
def handle_update(request) db.insert(first); db.update(second)
end
