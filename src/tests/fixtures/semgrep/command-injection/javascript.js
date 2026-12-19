const name = req.query.name;
child_process.exec(`echo ${name}`); // ruleid: javascript-command-injection
child_process.execFile("echo", [name]); // ok: javascript-command-injection
const shellCommand = req.query["command"];
// ruleid-next-line: javascript-command-injection
child_process.spawn(shellCommand, { shell: true });
// ok: javascript-command-injection
child_process.spawn("git", ["status"], { shell: false });

function koaShell(ctx) {
  // ruleid-next-line: javascript-command-injection
  exec("echo " + ctx.query.name);
  // ok: javascript-command-injection
  execFile("echo", ["fixed"]);
}
