import pay.PayGrpcKt
class S(val stub: PayGrpcKt.PayCoroutineStub, val repo: Repo) {
  suspend fun f() {
    stub.refund(r)  // effect: call Pay.refund
    repo.refund(r)  // not an effect
  }
}
