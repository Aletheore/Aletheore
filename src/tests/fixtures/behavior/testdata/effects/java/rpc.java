class S { PayGrpc.PayBlockingStub stub = PayGrpc.newBlockingStub(ch); Repo repo;
  void f() {
    stub.refund(r);  // effect: call Pay.refund
    repo.refund(r);  // not an effect
  }
}
