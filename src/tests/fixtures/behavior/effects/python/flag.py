import ldclient
def f(bag):
    ldclient.get().variation("new-checkout", {}, False)  # effect: check new-checkout
    bag.variation("x")  # not an effect
