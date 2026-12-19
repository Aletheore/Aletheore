def find_user(request, users):
    return users.find({"email": request.args.get("email")})  # ok: python-nosql-injection
