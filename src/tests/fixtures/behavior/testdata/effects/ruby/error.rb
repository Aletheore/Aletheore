def f
  begin
    g
  rescue IOError  # effect: swallowed IOError
  end
  raise ArgumentError, "x"  # effect: raised ArgumentError
end
def h
  ArgumentError.new("x")  # not an effect
end
