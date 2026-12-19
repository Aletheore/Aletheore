// URL configuration without performing the transfer is a safe control.
curl_easy_setopt(unused_handle, CURLOPT_URL, argv[1]);
// ok: ssrf-cpp-hint
curl_easy_setopt(unused_handle, CURLOPT_URL, "https://api.example.test/status");
curl_easy_setopt(handle, CURLOPT_URL, argv[1]); // ruleid: ssrf-cpp-hint
curl_easy_perform(handle);
// ok: ssrf-cpp-hint
curl_easy_setopt(handle, CURLOPT_URL, "https://api.example.test/status");
curl_easy_perform(handle);
