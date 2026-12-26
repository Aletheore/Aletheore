const crypto = require("crypto"); const jwt = require("jsonwebtoken");
function f(x, bag) {
  crypto.createHash("md5").update(x);  // effect: hash md5
  jwt.sign({}, "k", { expiresIn: "1h" });  // effect: sign jwt
  eval(x);  // effect: eval
  bag.createHash("md5");  // not an effect
}
