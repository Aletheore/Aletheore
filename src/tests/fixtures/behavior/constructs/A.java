@Dec("M_CLASSDEC")
class A extends Base {
  static { App.schedule("M_TOP"); }
  static final String LIMIT = "M_CONFIG";
  String ttl = "M_FIELD";
  @Param("M_PARAM")
  Object f(String x) {
    client.timeout = "M_ASSIGN";
    String local = "M_LOCAL";
    Opts opts = new Opts("M_OBJ");
    try { g(); } catch (Exception e) { log("M_CATCH"); }
    synchronized (lock("M_BLOCK")) { h(); }
    for (Item i : items("M_LOOP")) { k(i); }
    if (x.equals("M_COND")) { y = 1; }
    int z = x == "M_TERN" ? 1 : 2;
    run(q -> q.go("M_LAMBDA"));
    cache.remove("M_DEL");
    Object n = arr[M_INDEX];
    while (x != "M_WHILE") {}
    return Map.of("field", "M_RET");
  }
  void g(String x, boolean y) {
    pool.submit(() -> send("M_ASYNC"));
    if (x == "M_NESTED") { if (y) { deep(x); } }
    try { g(); } catch (M_EMPTYCATCH e) { }
  }
}
