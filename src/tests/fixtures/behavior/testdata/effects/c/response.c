#include <microhttpd.h>
int f(struct MHD_Connection *c, struct MHD_Response *r, struct bag *b) {
  MHD_add_response_header(r, "X-A", "1");  // effect: header X-A
  bag_queue_response(b, 404);  // not an effect
  return MHD_queue_response(c, MHD_HTTP_NOT_FOUND, r);  // effect: status 404
}
