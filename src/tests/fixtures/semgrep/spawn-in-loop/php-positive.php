// ruleid: thread-or-process-spawn-in-loop
foreach ($items as $item) {
    $thread = new Worker();
    $thread->start();
}
