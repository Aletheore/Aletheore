def render
  user_input = params[:name]
  raw(user_input) # ruleid: raw-html-output; ruleid: ruby-xss-taint
end

def render_safe
  user_input = params[:name]
  raw(ERB::Util.html_escape(user_input)) # ok: ruby-xss-taint; ok: raw-html-output
end
