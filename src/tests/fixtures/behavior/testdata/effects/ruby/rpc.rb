def f(repo)
  stub = Pay::Pay::Stub.new("x:1", :this_channel_is_insecure)
  stub.refund(r)  # effect: call Pay.refund
  repo.refund(r)  # not an effect
end
