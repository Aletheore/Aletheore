declare const child_process: { exec(command: string, options?: { timeout?: number }): void };
function unbounded(command: string): void {
  return child_process.exec(command); // ruleid: javascript-subprocess-no-timeout
}
function bounded(command: string): void {
  return child_process.exec(command, { timeout: 5000 }); // ok: javascript-subprocess-no-timeout
}
function optionsWithoutDeadline(command: string): void {
  return child_process.exec(command, { cwd: "/tmp" }); // ruleid: javascript-subprocess-no-timeout
}
