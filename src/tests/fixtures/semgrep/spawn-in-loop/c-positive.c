// ruleid: thread-or-process-spawn-in-loop
for (int i = 0; i < count; i++) {
    pthread_create(&threads[i], NULL, worker, &items[i]);
}
