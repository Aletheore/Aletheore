def as_json
  output = []
  users.each do |user|
    output << user.profile.name # ruleid: ruby-lazy-relation-in-serializer
  end
  output
end
