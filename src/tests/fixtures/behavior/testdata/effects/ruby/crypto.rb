require "digest"
def f(x, bag)
  Digest::MD5.hexdigest(x)  # effect: hash MD5
  Marshal.load(x)  # effect: deserialize marshal
  SecureRandom.hex(8)  # effect: random secure
  bag.hexdigest(x)  # not an effect
end
