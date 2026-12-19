declare const req: { query: { name: string } };
declare const child_process: { exec(command: string): void; execFile(command: string, args: string[]): void };
const name: string = req.query.name;
child_process.exec(`echo ${name}`); // ruleid: javascript-command-injection
child_process.execFile("echo", [name]); // ok: javascript-command-injection
