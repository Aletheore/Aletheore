#include <cstdlib>
void f(Job &job) {
  std::system("git status");  // effect: run git
  job.system("git status");  // not an effect
}
