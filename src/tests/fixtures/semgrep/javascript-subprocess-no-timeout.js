function unbounded(command) {
  return child_process.exec(command); // ruleid: javascript-subprocess-no-timeout
}

function bounded(command) {
  return child_process.exec(command, { timeout: 5000 }); // ok: javascript-subprocess-no-timeout
}

function optionsWithoutDeadline(command) {
  return child_process.exec(command, { cwd: "/tmp" }); // ruleid: javascript-subprocess-no-timeout
}
