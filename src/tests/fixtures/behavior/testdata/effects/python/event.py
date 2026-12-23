from kafka import KafkaProducer
p = KafkaProducer()
def f(sock):
    p.send("orders", b"x")  # effect: publish orders
    sock.send("orders")  # not an effect
