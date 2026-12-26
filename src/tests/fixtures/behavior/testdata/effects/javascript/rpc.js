const grpc = require("@grpc/grpc-js");
const { PayClient } = require("./pay_grpc_pb");
const pay = new PayClient("x:1", grpc.credentials.createInsecure());
function f(repo) {
  pay.refund({}, cb);  // effect: call Pay.refund
  repo.refund({});  // not an effect
}
