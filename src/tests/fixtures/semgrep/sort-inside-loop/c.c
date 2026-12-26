#include <stdlib.h>
void process(int *values, int count) {
  for (int i = 0; i < count; i++) {
    qsort(values, count, sizeof(int), compare); /* ruleid: c-sort-inside-loop */
  }
  qsort(values, count, sizeof(int), compare);
}
