std::system(argv[1]); // ruleid: command-injection-cpp-hint
execvp("git", (char *const[]){"git", "status", argv[1], nullptr}); // ok: command-injection-cpp-hint
