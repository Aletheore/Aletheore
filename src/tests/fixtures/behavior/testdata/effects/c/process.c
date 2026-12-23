#include <stdlib.h>
void f(struct job *j) {
  system("git status");  // effect: run git
  job_system(j, "git status");  // not an effect
}
