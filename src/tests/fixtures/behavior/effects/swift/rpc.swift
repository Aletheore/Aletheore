import GRPC
func f(ch: GRPCChannel, repo: Repo) {
  let client = Pay_PayNIOClient(channel: ch)
  client.refund(r)  // effect: call Pay.refund
  repo.refund(r)  // not an effect
}
