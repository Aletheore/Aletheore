require "flipper"
def f(bag)
  go if Flipper.enabled?(:new_checkout)  # effect: check new_checkout
  bag.enabled?(:x)  # not an effect
end
