class Order < ApplicationRecord
  validates :name, presence: true  # effect: required name
  validates :amount, numericality: { greater_than: 0 }  # effect: range amount
  attribute :size  # not an effect
end
