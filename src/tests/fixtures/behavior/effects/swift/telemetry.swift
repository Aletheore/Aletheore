import os
let log = Logger()
func f(tree: Tree) {
  log.error("x")  // effect: log error
  tree.error("x")  // not an effect
}
