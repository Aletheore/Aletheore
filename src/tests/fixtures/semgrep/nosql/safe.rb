def find_active_users
  User.where(active: true)
end
