const { Worker } = require("worker_threads");
function f(shop) {
  new Worker("./job.js");  // effect: spawn ./job.js
  setTimeout(g, 500);  // effect: sleep 500
  new shop.Employee("./job.js");  // not an effect
}
