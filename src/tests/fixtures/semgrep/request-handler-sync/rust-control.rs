fn handle_request(request: Request) { client.execute(request.timeout(Duration::from_secs(5))); }
