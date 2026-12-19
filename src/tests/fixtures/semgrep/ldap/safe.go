package sample

func search(user string) {
	ldap.NewSearchRequest("ou=people", ldap.ScopeWholeSubtree, 0, 0, 0, false, "(uid={0})", []string{"uid"}, nil) // ok: go-ldap-injection
}
