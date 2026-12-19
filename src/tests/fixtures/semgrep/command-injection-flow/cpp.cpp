std::system(argv[1]); // ruleid: command-injection-cpp-hint
execvp("git", (char *const[]){"git", "status", argv[1], nullptr}); // ok: command-injection-cpp-hint
execl("/bin/sh", "sh", "-c", argv[1], (char *)nullptr); // ruleid: command-injection-cpp-hint
execlp("sh", "sh", "-c", argv[1], (char *)nullptr); // ruleid: command-injection-cpp-hint
int safe_count = std::stoi(argv[1]);
std::string safe_command = "echo " + std::to_string(safe_count);
// ok: command-injection-cpp-hint
std::system(safe_command.c_str());
