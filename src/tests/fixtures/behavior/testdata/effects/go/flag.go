package a

import ld "github.com/launchdarkly/go-server-sdk/v7"
func f(c *ld.LDClient, bag Bag) {
	c.BoolVariation("new-checkout", u, false)  // effect: check new-checkout
	bag.BoolVariation("x", u, false)  // not an effect
}
