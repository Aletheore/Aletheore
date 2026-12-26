const fs = require("fs");
function f(store) {
  fs.writeFileSync("/data/a.txt", "x");  // effect: write /data/a.txt
  fs.unlinkSync("/data/a.txt");  // effect: delete /data/a.txt
  store.writeFileSync("a");  // not an effect
}
