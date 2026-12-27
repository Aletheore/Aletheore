import redis
r = redis.Redis()
def f(d):
    r.setex("user:1", 60, "x")  # effect: write user:1
    r.delete("user:1")  # effect: delete user:1
    d = {}
    d.get("user:2")  # not an effect
