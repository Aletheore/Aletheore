// ruleid: thread-or-process-spawn-in-loop
for (const item of items) {
  child_process.spawn('worker', [item])
}
