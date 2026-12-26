using System.Security.Cryptography;
class S { Bag bag;
  void F(byte[] x) {
    MD5.HashData(x);  // effect: hash MD5
    RandomNumberGenerator.GetBytes(8);  // effect: random secure
    bag.HashData(x);  // not an effect
  }
}
