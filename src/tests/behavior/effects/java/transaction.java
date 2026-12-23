import org.springframework.transaction.annotation.Transactional;
class S {
  @Transactional  // effect: begin
  void f() {}
  @Traced  // not an effect
  void g() {}
}
