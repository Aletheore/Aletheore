#include <stdlib.h>

int free_then_read_other(void) {
    int other = 7;
    int *value = malloc(sizeof(int));
    if (value == NULL) return other;
    free(value);
    return other; // ok: c-use-after-free-hint
}

int free_then_read_replacement(void) {
    int *value = malloc(sizeof(int));
    if (value == NULL) return 0;
    free(value);
    value = malloc(sizeof(int));
    if (value == NULL) return 0;
    return *value; // ok: c-use-after-free-hint
}
