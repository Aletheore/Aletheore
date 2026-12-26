// ruleid: thread-or-process-spawn-in-loop
for (const item of items) {
  new Worker('./worker.js', { workerData: item })
}
