def find_user(request, conn, base, scope):
    name = request.args.get("name")
    return conn.search_s(base, scope, "(uid=" + name + ")")  # ruleid: python-ldap-injection
