items.each do |item|
  # ruleid-next-line: ruby-database-query-in-loop
  Child.where(parent_id: item.id)
end
