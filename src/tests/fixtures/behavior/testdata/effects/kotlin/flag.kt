import io.getunleash.Unleash
class S(val unleash: Unleash, val bag: Bag) {
  fun f() {
    if (unleash.isEnabled("new-checkout")) go()  // effect: check new-checkout
    bag.isEnabled("x")  // not an effect
  }
}
