package sample

func search(request *http.Request) {
	filter := "(uid=" + request.URL.Query().Get("uid") + ")"
	ldap.NewSearchRequest("ou=people", ldap.ScopeWholeSubtree, 0, 0, 0, false, filter, []string{"uid"}, nil) // ruleid: go-ldap-injection
}
