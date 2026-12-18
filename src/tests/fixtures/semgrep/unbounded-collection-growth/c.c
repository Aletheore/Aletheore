#include <stdlib.h>
void run(char *buffer) {
  while (1) {
    buffer = realloc(buffer, next_size()); /* ruleid: c-unbounded-collection-growth */
  }
}
