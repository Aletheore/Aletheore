def f(cat)
  Thread.new { g }  # effect: spawn g
  sleep(5)  # effect: sleep 5
  cat.sleep(5)  # not an effect
end
