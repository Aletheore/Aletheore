class Order < ApplicationRecord; end
def f(album)
  Order.create!(id: 1)  # effect: write orders
  Order.where(id: 1).delete_all  # effect: delete orders
  Order.find(1)  # effect: read orders
  album.create!(id: 1)  # not an effect
end
