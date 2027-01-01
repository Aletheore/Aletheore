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

const cliValue = process.argv[2];
child_process.execSync(`echo ${cliValue}`); // ruleid: javascript-command-injection
const configuredCommand = process.env.COMMAND;
child_process.exec(configuredCommand); // ruleid: javascript-command-injection
// ok: javascript-command-injection
child_process.execFileSync("echo", [process.env.MESSAGE]);
const safeCount = Number(process.argv[2]);
// ok: javascript-command-injection
child_process.exec(`echo ${safeCount}`);
