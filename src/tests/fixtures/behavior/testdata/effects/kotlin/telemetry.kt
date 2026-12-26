import org.slf4j.LoggerFactory
val log = LoggerFactory.getLogger("a")
fun f(tree: Tree) {
  log.info("x")  // effect: log info
  tree.info("x")  // not an effect
}
