// ruleid: thread-or-process-spawn-in-loop
for _, item := range items {
  go process(item)
}
