value = params[:value]
Regexp.new('^[a-z0-9]+$').match(value) # ok: ruby-regex-redos-taint-hint
