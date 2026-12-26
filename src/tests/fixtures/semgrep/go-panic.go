package main

func handle(input []byte) {
	if len(input) == 0 {
		panic("empty input") // ruleid: go-panic
	}
}

func handleSafe(input []byte) error {
	if len(input) == 0 {
		return ErrEmpty
	}
	return nil
}
