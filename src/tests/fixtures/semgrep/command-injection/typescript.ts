declare const req: { query: { name: string } };
declare const child_process: { exec(command: string): void; execFile(command: string, args: string[]): void };
const name: string = req.query.name;
child_process.exec(`echo ${name}`); // ruleid: javascript-command-injection
child_process.execFile("echo", [name]); // ok: javascript-command-injection
const shellCommand: string = req.query["command"];
// ruleid-next-line: javascript-command-injection
child_process.spawn(shellCommand, { shell: true });
// ok: javascript-command-injection
child_process.spawn("git", ["status"], { shell: false });

function koaShell(ctx: KoaContext) {
  // ruleid-next-line: javascript-command-injection
  exec("echo " + ctx.params.name);
  // ok: javascript-command-injection
  execFile("echo", ["fixed"]);
}
