function serializeUsers(users: User[]) {
  return users.map((user) => ({ displayName: user.displayName }))
}
