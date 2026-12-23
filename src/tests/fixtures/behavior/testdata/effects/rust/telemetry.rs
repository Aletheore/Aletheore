use tracing::error;
fn f(tree: Tree) {
    error!(email = %e, "x");  // effect: log error
    tree.error("x");  // not an effect
}
