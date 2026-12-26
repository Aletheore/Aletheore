<?php
App::schedule("M_TOP");
const LIMIT = "M_CONFIG";
#[Dec("M_CLASSDEC")]
class A extends Base {
  public $ttl = "M_FIELD";
  function f($x, $d = "M_PARAM") {
    $client->timeout = "M_ASSIGN";
    $local = "M_LOCAL";
    $opts = ["verify" => "M_OBJ"];
    try { g(); } catch (Exception $e) { log("M_CATCH"); }
    DB::transaction("M_BLOCK", function () { h(); });
    foreach (items("M_LOOP") as $i) { k($i); }
    if ($x == "M_COND") { $y = 1; }
    $z = $x == "M_TERN" ? 1 : 2;
    run(fn($q) => $q->go("M_LAMBDA"));
    unset($cache["M_DEL"]);
    $n = $_ENV["M_INDEX"];
    while ($x != "M_WHILE") {}
    return ["field" => "M_RET"];
  }
  function g($x, $y) {
    if ($x == "M_NESTED") { if ($y) { deep($x); } }
    try { g(); } catch (M_EMPTYCATCH $e) { }
  }
}
