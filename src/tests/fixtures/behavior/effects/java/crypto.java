import java.security.MessageDigest;
class S { Bag bag;
  void f() throws Exception {
    MessageDigest.getInstance("MD5");  // effect: hash MD5
    javax.crypto.Cipher.getInstance("DES/ECB/PKCS5Padding");  // effect: encrypt DES/ECB/PKCS5Padding
    new java.io.ObjectInputStream(in).readObject();  // effect: deserialize java
    bag.getInstance("MD5");  // not an effect
  }
}
