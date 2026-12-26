def walk(node, depth: 0)
  return if node.nil? || depth >= 10
  walk(node.parent, depth + 1)
end
