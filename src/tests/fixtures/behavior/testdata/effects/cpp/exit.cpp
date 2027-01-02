#include <csignal>
#include <cstdlib>
void f(Door &door) {
  std::signal(SIGTERM, g);  // effect: signal SIGTERM
  door.exit(2);  // not an effect
  std::exit(2);  // effect: exit 2
}
