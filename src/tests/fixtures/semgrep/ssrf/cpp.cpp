// ruleid-next-line: ssrf-cpp-hint
curl_easy_setopt(handle, CURLOPT_URL, argv[1]);
// ok: ssrf-cpp-hint
curl_easy_setopt(handle, CURLOPT_URL, "https://api.example.test/status");
