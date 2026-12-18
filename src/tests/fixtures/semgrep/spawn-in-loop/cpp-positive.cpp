// ruleid: thread-or-process-spawn-in-loop
for (auto item : items) {
    std::thread([item] { process(item); }).detach();
}
