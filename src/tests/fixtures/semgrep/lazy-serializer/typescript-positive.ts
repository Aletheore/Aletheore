function serializeUsers(users: User[]) {
  return users.map((user) => ({ profile: user.profile.name })) // ruleid: javascript-lazy-relation-in-serializer
}
