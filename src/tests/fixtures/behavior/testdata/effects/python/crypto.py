import hashlib, pickle, random, secrets
def f(x, bag):
    hashlib.md5(x)  # effect: hash md5
    pickle.loads(x)  # effect: deserialize pickle
    secrets.token_hex(8)  # effect: random secure
    random.random()  # effect: random insecure
    bag.md5(x)  # not an effect
