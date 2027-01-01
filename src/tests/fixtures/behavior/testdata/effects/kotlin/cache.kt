import org.springframework.cache.annotation.CacheEvict
class S {
  @CacheEvict("users")  // effect: delete users
  fun f() {}
  @Named("users")  // not an effect
  fun g() {}
}
