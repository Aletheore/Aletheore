import { createCipheriv, randomBytes } from "crypto"; import bcrypt from "bcrypt";
export function f(k: Buffer, bag: Bag) {
  createCipheriv("aes-128-ecb", k, null);  // effect: encrypt aes-128-ecb
  bcrypt.hash("x", 12);  // effect: hash bcrypt
  Math.random();  // effect: random insecure
  bag.hash("x");  // not an effect
}
