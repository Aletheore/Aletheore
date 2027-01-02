require "net/http"
def f(q)
  Net::HTTP.post(URI("https://x.io/pay"), "x")  # effect: POST /pay
  q.post("x")  # not an effect
end
