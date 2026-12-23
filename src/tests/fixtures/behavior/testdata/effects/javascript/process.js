const { exec } = require("child_process");
function f(re) {
  exec("git status");  // effect: run git
  re.exec("git status");  // not an effect
}
