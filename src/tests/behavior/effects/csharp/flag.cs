using Microsoft.FeatureManagement;
class S { IFeatureManager features; Bag bag;
  async Task F() {
    if (await features.IsEnabledAsync("NewCheckout")) Go();  // effect: check NewCheckout
    await bag.IsEnabledAsync("x");  // not an effect
  }
}
