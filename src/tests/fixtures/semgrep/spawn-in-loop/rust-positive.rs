// ruleid: thread-or-process-spawn-in-loop
for item in items {
    std::thread::spawn(move || process(item));
}
