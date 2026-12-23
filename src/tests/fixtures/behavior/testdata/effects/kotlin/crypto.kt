import java.security.MessageDigest
fun f(bag: Bag) {
  MessageDigest.getInstance("SHA-1")  // effect: hash SHA-1
  bag.getInstance("SHA-1")  // not an effect
}
