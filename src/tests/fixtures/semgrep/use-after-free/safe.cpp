void run(Resource *resource) {
    delete resource;
    resource = create_resource();
    resource->run(); // ok: cpp-use-after-free-hint
}

int read_replacement_after_delete(int *value) {
    delete value;
    value = new int(7);
    return *value; // ok: cpp-use-after-free-hint
}

struct Item { int value; };
int read_replacement_field_after_delete(Item *item) {
    delete item;
    item = new Item{7};
    return item->value; // ok: cpp-use-after-free-hint
}
