package a

import pb "x.io/pay"
func f(conn *grpc.ClientConn, repo Repo) {
	c := pb.NewPayClient(conn)
	c.Refund(ctx, r)  // effect: call Pay.Refund
	repo.Refund(ctx, r)  // not an effect
}
