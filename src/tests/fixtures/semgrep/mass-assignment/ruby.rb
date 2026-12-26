# ruleid-next-line: mass-assignment-ruby-hint
User.new(params)
# ok: mass-assignment-ruby-hint
User.new(name: params[:name])
