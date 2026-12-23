import org.togglz.core.manager.FeatureManager;
class S { FeatureManager features; Bag bag;
  void f() {
    if (features.isActive(NEW_CHECKOUT)) go();  // effect: check NEW_CHECKOUT
    bag.isActive(X);  // not an effect
  }
}
