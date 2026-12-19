void run(Resource *resource) {
    delete resource;
    resource = create_resource();
    resource->run(); // ok: cpp-use-after-free-hint
}
