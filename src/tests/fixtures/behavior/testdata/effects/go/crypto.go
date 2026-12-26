package a

import ("crypto/md5"; "crypto/tls"; "math/rand")
func f(b []byte, bag Bag) {
	md5.Sum(b)  // effect: hash md5
	rand.Int()  // effect: random insecure
	_ = tls.Config{InsecureSkipVerify: true}  // effect: tls insecure
	bag.Sum(b)  // not an effect
}
