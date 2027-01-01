value = params[:value]
Regexp.new('(a+)+$').match(value) # ruleid: ruby-regex-redos-taint-hint
Regexp.new('((a|b)+)+$', Regexp::IGNORECASE).match(value) # ruleid: ruby-regex-redos-taint-hint
