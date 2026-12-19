system(argv[1]); // ruleid: command-injection-c-hint
execl("/usr/bin/git", "git", "status", argv[1], (char *)0); // ok: command-injection-c-hint
execl("/bin/sh", "sh", "-c", argv[1], (char *)0); // ruleid: command-injection-c-hint
execlp("sh", "sh", "-c", argv[1], (char *)0); // ruleid: command-injection-c-hint
int safe_count = atoi(argv[1]);
snprintf(command, sizeof(command), "echo %d", safe_count);
// ok: command-injection-c-hint
system(command);
