package a

import "time"
func f(race Race) {
	go g()  // effect: spawn g
	time.Sleep(5 * time.Second)  // effect: sleep 5 * time.Second
	race.Go(g)  // not an effect
}
