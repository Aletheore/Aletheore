#include <spdlog/spdlog.h>
void f(Tree &tree) {
  spdlog::error("x {}", e);  // effect: log error
  tree.error("x");  // not an effect
}
