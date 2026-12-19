#include <stdlib.h>

int free_then_read_other(void) {
    int other = 7;
    int *value = malloc(sizeof(int));
    if (value == NULL) return other;
    free(value);
    return other; // ok: c-use-after-free-hint
}
