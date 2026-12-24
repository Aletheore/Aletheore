using Grpc.Net.Client;
class S { Repo repo;
  async Task F() {
    var client = new Pay.PayClient(GrpcChannel.ForAddress("https://x"));
    await client.RefundAsync(r);  // effect: call Pay.Refund
    await repo.RefundAsync(r);  // not an effect
  }
}
