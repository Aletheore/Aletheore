import org.springframework.security.access.prepost.PreAuthorize;
class S {
  @PreAuthorize("hasRole('ADMIN')")  // effect: role ADMIN
  void f() {}
  @Named("ADMIN")  // not an effect
  void g() {}
}
