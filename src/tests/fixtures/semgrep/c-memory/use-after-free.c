#include <stdlib.h>

int read_after_free(void) {
    int *value = malloc(sizeof(int));
    if (value == NULL) return 0;
    free(value); // ruleid: c-use-after-free-hint
    return value[0];
}

int dereference_after_free(void) {
    int *value = malloc(sizeof(int));
    if (value == NULL) return 0;
    free(value); // ruleid: c-use-after-free-hint
    return *value;
}

int field_after_free(void) {
    struct Item { int value; };
    struct Item *item = malloc(sizeof(struct Item));
    if (item == NULL) return 0;
    free(item); // ruleid: c-use-after-free-hint
    return item->value;
}
