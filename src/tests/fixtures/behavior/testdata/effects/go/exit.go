package a

import ("os"; "os/signal"; "syscall")
func f(door Door) {
	signal.Notify(ch, syscall.SIGTERM)  // effect: signal SIGTERM
	door.Exit(2)  // not an effect
	os.Exit(2)  // effect: exit 2
}
