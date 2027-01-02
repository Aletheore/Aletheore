def process(values, rows)
  for row in rows do
    values.sort! # ruleid: ruby-sort-inside-loop
  end
  values.sort!
end
