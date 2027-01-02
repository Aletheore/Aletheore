// ruleid: thread-or-process-spawn-in-loop
for (item in items) {
    thread { process(item) }
}
