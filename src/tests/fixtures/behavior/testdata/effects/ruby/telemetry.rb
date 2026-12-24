def f(tree)
  Rails.logger.error("x")  # effect: log error
  tree.error("x")  # not an effect
end
