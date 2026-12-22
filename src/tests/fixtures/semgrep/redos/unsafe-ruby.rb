value = params[:value]
Regexp.new('(a+)+$').match(value) # ruleid: ruby-regex-redos-taint-hint
