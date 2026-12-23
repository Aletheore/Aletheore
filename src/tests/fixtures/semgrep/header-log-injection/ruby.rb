# ruleid-next-line: header-log-injection-ruby-hint
response.headers["X-Name"] = params[:name]
# ruleid-next-line: header-log-injection-ruby-hint
logger.error(params[:message])
stream :keep_open do |out|
  out << "data: #{params[:message]}\n\n" # ruleid: header-log-injection-ruby-hint
end
connections.each do |out|
  out << "data: #{params[:message]}\n\n" # ruleid: header-log-injection-ruby-hint
end
# ok: header-log-injection-ruby-hint
renderer.render(params[:view])
# ok: header-log-injection-ruby-hint
logger.render(params[:view])
# ok: header-log-injection-ruby-hint
response.headers["X-Name"] = "safe"

