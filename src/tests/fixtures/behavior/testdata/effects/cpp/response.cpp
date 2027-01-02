#include <crow.h>
crow::response f(Bag &bag, bool a) {
  bag.response(404);  // not an effect
  return crow::response(404);  // effect: status 404
}
