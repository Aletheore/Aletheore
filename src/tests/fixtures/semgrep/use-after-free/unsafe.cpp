void run(Resource *resource) {
    delete resource; // ruleid: cpp-use-after-free-hint
    resource->run();
}

int read_after_delete(int *value) {
    delete value; // ruleid: cpp-use-after-free-hint
    return *value;
}

int read_array_after_delete(int *values) {
    delete[] values; // ruleid: cpp-use-after-free-hint
    return values[0];
}

int read_after_free(int *value) {
    free(value); // ruleid: cpp-use-after-free-hint
    return *value;
}

struct Item { int value; };
int read_field_after_delete(Item *item) {
    delete item; // ruleid: cpp-use-after-free-hint
    return item->value;
}
