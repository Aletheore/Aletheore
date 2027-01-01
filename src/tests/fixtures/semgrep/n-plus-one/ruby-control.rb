children = Child.where(parent_id: ids)
items.each do |item|
  consume(children)
end
