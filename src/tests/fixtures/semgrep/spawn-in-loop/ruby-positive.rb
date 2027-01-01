# ruleid: thread-or-process-spawn-in-loop
items.each do |item|
  Thread.new { process(item) }
end
