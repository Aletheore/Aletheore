def f(bank)
  ActiveRecord::Base.transaction { go }  # effect: begin
  bank.transaction { go }  # not an effect
end
