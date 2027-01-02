// ruleid: thread-or-process-spawn-in-loop
for item in items {
    DispatchQueue.global().async { process(item) }
}
