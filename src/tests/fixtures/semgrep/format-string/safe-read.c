#include <stdio.h>

void handler(void) {
  char format[128];
  fgets(format, sizeof format, stdin);
  printf("%s", format); // ok: c-format-string-taint
}
