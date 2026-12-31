func f() throws {
  do { try g() } catch is IOError { }  // effect: swallowed IOError
  _ = try? g()  // effect: swallowed
  throw MyError.bad  // effect: raised MyError.bad
}
func h() -> MyError { return MyError.bad }  // not an effect
