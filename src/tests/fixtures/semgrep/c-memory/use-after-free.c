#include <stdlib.h>

int read_after_free(void) { // ruleid: c-use-after-free-hint
    int *value = malloc(sizeof(int));
    if (value == NULL) return 0;
    free(value);
    return value[0];
}
