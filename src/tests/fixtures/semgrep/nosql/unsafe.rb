def find_users(params)
  User.where(params) # ruleid: ruby-nosql-injection
end
