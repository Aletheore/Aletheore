using Microsoft.Extensions.Logging;
class S { ILogger<S> log; Tree tree;
  void F() {
    log.LogError("x {Email}", e);  // effect: log error
    tree.LogError("x");  // not an effect
  }
}
