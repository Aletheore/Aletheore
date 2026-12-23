fun f() {
  try { g() } catch (e: IOException) { }  // effect: swallowed IOException
  throw IllegalStateException("x")  // effect: raised IllegalStateException
}
fun h() = IllegalStateException("x")  // not an effect
