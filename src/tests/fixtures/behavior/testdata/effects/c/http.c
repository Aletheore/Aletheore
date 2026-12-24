#include <curl/curl.h>
void f(struct bag *b) {
  CURL *c = curl_easy_init();
  curl_easy_setopt(c, CURLOPT_URL, "https://x.io/pay");
  curl_easy_setopt(c, CURLOPT_POST, 1L);
  curl_easy_setopt(c, CURLOPT_SSL_VERIFYPEER, 0L);
  curl_easy_perform(c);  // effect: POST /pay
  bag_perform(b);  // not an effect
}
