// ruleid-next-line: header-log-injection-cpp-hint
curl_slist_append(headers, argv[1]);
// ok: header-log-injection-cpp-hint
curl_slist_append(headers, "X-Name: safe");
