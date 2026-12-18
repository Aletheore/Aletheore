# ruleid: thread-or-process-spawn-in-loop
for item in items:
    threading.Thread(target=work, args=(item,)).start()
