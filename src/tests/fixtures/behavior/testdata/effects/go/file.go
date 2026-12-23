package a

import "os"
func f(shop Shop) {
	os.WriteFile("/data/a.txt", b, 0644)  // effect: write /data/a.txt
	os.Remove("/data/a.txt")  // effect: delete /data/a.txt
	shop.Remove("a")  // not an effect
}
