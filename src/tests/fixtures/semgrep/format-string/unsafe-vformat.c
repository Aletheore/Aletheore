#include <stdarg.h>
#include <stdio.h>

void handler(void) {
  char format[128];
  fgets(format, sizeof format, stdin);
  va_list args;
  vprintf(format, args); // ruleid: c-format-string-taint
}
