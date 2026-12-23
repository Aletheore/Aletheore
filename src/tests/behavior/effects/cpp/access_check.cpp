void f(User &user, Doc &doc) {
  if (!user.is_admin()) { throw Forbidden(); }  // effect: role is_admin()
  if (doc.empty()) { return; }  // not an effect
}
