def search(params)
  filter = "(uid=#{params[:uid]})"
  Net::LDAP::Filter.construct(filter) # ruleid: ruby-ldap-injection
end
