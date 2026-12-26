# ruleid-next-line: template-injection-ruby-hint
ERB.new(params[:template])
# ok: template-injection-ruby-hint
ERB.new("Hello <%= user %>")
