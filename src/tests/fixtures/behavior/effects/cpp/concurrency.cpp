#include <chrono>
#include <thread>
void f(Cat &cat) {
  std::thread t(g);  // effect: spawn g
  std::this_thread::sleep_for(std::chrono::seconds(5));  // effect: sleep std::chrono::seconds(5)
  cat.sleep_for(5);  // not an effect
}
