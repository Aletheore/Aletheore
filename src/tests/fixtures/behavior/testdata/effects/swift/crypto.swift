import CryptoKit
func f(x: Data, bag: Bag) {
  _ = Insecure.MD5.hash(data: x)  // effect: hash MD5
  bag.hash(data: x)  // not an effect
}
