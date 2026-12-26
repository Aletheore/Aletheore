def as_json
  output = []
  users.each do |user|
    output << user.display_name
  end
  output
end
