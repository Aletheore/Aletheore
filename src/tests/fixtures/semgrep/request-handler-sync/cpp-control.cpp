void handleRequest(Request *request) { curl_easy_setopt(handle, CURLOPT_TIMEOUT, 5); curl_easy_perform(handle); }
