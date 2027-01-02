app.Schedule("M_TOP");
[Dec("M_CLASSDEC")]
class A : Base {
  const string LIMIT = "M_CONFIG";
  string ttl = "M_FIELD";
  object F(string x, string d = "M_PARAM") {
    client.Timeout = "M_ASSIGN";
    var local = "M_LOCAL";
    var opts = new Opts { Verify = "M_OBJ" };
    try { G(); } catch (Exception e) { Log("M_CATCH"); }
    using (var t = db.Begin("M_BLOCK")) { H(); }
    foreach (var i in Items("M_LOOP")) { K(i); }
    if (x == "M_COND") { y = 1; }
    var z = x == "M_TERN" ? 1 : 2;
    Run(q => q.Go("M_LAMBDA"));
    cache.Remove("M_DEL");
    var n = env["M_INDEX"];
    while (x != "M_WHILE") {}
    return new { field = "M_RET" };
  }
  string E() => "M_EXPR";
  async Task G(string x, bool y) {
    await Send("M_ASYNC");
    if (x == "M_NESTED") { if (y) { Deep(x); } }
    try { G(); } catch (M_EMPTYCATCH) { }
  }
}
