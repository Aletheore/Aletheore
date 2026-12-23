def f(door)
  Signal.trap("TERM") { g }  # effect: signal TERM
  door.exit(2)  # not an effect
  exit(2)  # effect: exit 2
end
