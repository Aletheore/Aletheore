# ruleid-next-line: ruby-unbounded-recursion
def walk(node)
  return if node.nil?
  walk(node.parent)
end
