#include <stdio.h>

void handler(void) {
  char format[128];
  fgets(format, sizeof format, stdin);
  printf(format); // ruleid: c-format-string-taint
}
