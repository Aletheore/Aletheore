// ruleid: thread-or-process-spawn-in-loop
foreach (var item in items) {
    Task.Run(() => Process(item));
}
