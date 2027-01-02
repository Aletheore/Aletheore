import org.slf4j.*;
class S { static final Logger log = LoggerFactory.getLogger(S.class); Tree tree;
  void f() {
    log.warn("x {}", 1);  // effect: log warn
    tree.warn("x");  // not an effect
  }
}
