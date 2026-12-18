def find_service(conn, base, scope):
    return conn.search_s(base, scope, "(uid=service-account)")
