def find_active_users
  User.where(active: true) # ok: ruby-nosql-injection
end
