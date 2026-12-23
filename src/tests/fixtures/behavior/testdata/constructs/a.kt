val boot = app.schedule("M_TOP")
val LIMIT = "M_CONFIG"
@Dec("M_CLASSDEC")
class A : Base() {
  val ttl = "M_FIELD"
  fun f(x: String, d: String = "M_PARAM"): Any {
    client.timeout = "M_ASSIGN"
    val local = "M_LOCAL"
    val opts = Opts(verify = "M_OBJ")
    try { g() } catch (e: Exception) { log("M_CATCH") }
    transaction("M_BLOCK") { h() }
    for (i in items("M_LOOP")) { k(i) }
    if (x == "M_COND") { y = 1 }
    val z = if (x == "M_TERN") 1 else 2
    run { q -> q.go("M_LAMBDA") }
    cache.remove("M_DEL")
    val n = env["M_INDEX"]
    while (x != "M_WHILE") {}
    return mapOf("field" to "M_RET")
  }
  fun e() = "M_EXPR"
  suspend fun g(x: String, y: Boolean) {
    launch { send("M_ASYNC") }
    if (x == "M_NESTED") { if (y) { deep(x) } }
    try { g() } catch (e: M_EMPTYCATCH) { }
  }
}
