def get_value(values, index)
  if index <= values.length # ruleid: off-by-one-index-upper-bound
    values[index]
  end
end
def get_safe(values, index)
  values[index] if index < values.length
end
