package a

import "errors"
func f() error {
	_ = g()  // effect: swallowed
	return errors.New("x")  // effect: returned errors.New
}
func g() error { return nil }  // not an effect
