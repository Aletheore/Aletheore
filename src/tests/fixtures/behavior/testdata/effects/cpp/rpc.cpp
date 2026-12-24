#include <grpcpp/grpcpp.h>
void f(Repo &repo, grpc::ClientContext &ctx) {
  auto stub = Pay::NewStub(ch);
  stub->Refund(&ctx, r, &out);  // effect: call Pay.Refund
  repo.Refund(r);  // not an effect
}
