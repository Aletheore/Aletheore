#include <iostream>
#include <cstdio>

void handler() {
  char format[128];
  std::cin.read(format, sizeof format);
  std::printf("%s", format); // ok: c-format-string-taint
}
