const { exec, execFile, spawn } = require("child_process");
exec(`echo ${userValue}`); // ruleid: shell-command-construction
spawn("bash", ["-c", command]); // ruleid: shell-command-construction
execFile("echo", [userValue]);
