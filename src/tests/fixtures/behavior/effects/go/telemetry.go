package a

import "log/slog"
func f(tree Tree) {
	slog.Error("x", "email", e)  // effect: log error
	tree.Error("x")  // not an effect
}
