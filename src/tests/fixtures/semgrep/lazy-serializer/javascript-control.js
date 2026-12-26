function serializeUsers(users) {
  return users.map((user) => ({ displayName: user.displayName }))
}
