def f(m)
  Rails.cache.write("user:1", "x", expires_in: 60)  # effect: write user:1
  Rails.cache.delete("user:1")  # effect: delete user:1
  m.write("user:2", "x")  # not an effect
end
