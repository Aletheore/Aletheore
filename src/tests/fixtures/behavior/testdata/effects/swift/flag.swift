import LaunchDarkly
func f(bag: Bag) {
  if LDClient.get()!.boolVariation(forKey: "new-checkout", defaultValue: false) { go() }  // effect: check new-checkout
  bag.boolVariation(forKey: "x")  // not an effect
}
