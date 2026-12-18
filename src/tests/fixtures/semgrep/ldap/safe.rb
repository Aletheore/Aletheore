def search(user)
  Net::LDAP::Filter.construct("(uid=#{escape_filter(user)})")
end
