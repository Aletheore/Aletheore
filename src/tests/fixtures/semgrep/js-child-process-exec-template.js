// Fixture for js-child-process-exec-template. Lines marked `// ruleid:` must be
// reported; `// ok:` lines must stay silent.

const { exec, execSync, execFile, spawn } = require("child_process");

function unsafeTemplateQuery(req, res) {
  // ruleid: js-child-process-exec-template
  exec(`ls ${req.query.dir}`, (err, stdout) => {
    res.send(stdout);
  });
}

function unsafeConcatBody(req) {
  // ruleid: js-child-process-exec-template
  return execSync("git status " + req.body.repo);
}

function safeExecFile(req, res) {
  // ok: js-child-process-exec-template
  execFile("ls", [req.query.dir], (err, stdout) => {
    res.send(stdout);
  });
}

function safeSpawn(req) {
  // ok: js-child-process-exec-template
  return spawn("ls", [req.params.dir]);
}

function safeConstantExec() {
  // ok: js-child-process-exec-template
  exec("ls -la");
}
