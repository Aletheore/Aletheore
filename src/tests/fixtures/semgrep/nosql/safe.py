def find_user(request, users):
    return users.find({"email": request.args.get("email")})  # ok: python-nosql-injection

def find_active_user(users):
    return users.find({"active": True})  # ok: python-nosql-injection
