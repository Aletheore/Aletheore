// ruleid-next-line: ssrf-c-hint
curl_easy_setopt(handle, CURLOPT_URL, argv[1]);
// ok: ssrf-c-hint
curl_easy_setopt(handle, CURLOPT_URL, "https://api.example.test/status");
