def search(user)
  Net::LDAP::Filter.construct("(uid=#{escape_filter(user)})") # ok: ruby-ldap-injection
end
