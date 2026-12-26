// ruleid: thread-or-process-spawn-in-loop
for (Item item : items) {
    new Thread(() -> process(item)).start();
}
