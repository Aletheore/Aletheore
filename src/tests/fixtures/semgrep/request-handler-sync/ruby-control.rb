def handle_request(request); Net::HTTP.start(host, open_timeout: 5, read_timeout: 5) { |http| http.get(uri) }; end
