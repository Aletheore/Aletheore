import grpc
from pay_pb2_grpc import PayStub
def f(ch, repo):
    stub = PayStub(grpc.insecure_channel("x:1"))
    stub.Refund(1)  # effect: call Pay.Refund
    repo.Refund(1)  # not an effect
