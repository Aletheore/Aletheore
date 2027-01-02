# ruleid-next-line: open-redirect-python-hint
redirect(request.args.get("next"))
# ok: open-redirect-python-hint
redirect("/account")
