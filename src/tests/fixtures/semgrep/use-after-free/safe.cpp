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
