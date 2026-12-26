def f(n)
  $total += n  # effect: write $total
  local = 0
  local += n  # not an effect
end
