#include <cstdarg>
#include <cstdio>

void handler() {
  std::va_list args;
  std::vprintf("%s", args); // ok: c-format-string-taint
}
