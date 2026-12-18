function serializeUsers(users) {
  return users.map((user) => ({ profile: user.profile.name })) // ruleid: javascript-lazy-relation-in-serializer
}
