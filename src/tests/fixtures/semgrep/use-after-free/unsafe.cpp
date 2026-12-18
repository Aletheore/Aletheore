void run(Resource *resource) {
    delete resource; // ruleid: cpp-use-after-free-hint
    resource->run();
}
