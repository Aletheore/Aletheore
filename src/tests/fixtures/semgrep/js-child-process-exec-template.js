// Fixture for js-child-process-exec-template: annotated lines are expected to be
// reported or to stay silent as marked below.

const { exec, execSync, execFile, spawn } = require("child_process");
const cp = require("child_process");
const db = openDatabase();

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

function unsafeNamespaceCall(req) {
  // ruleid: js-child-process-exec-template
  return cp.exec(`ls ${req.query.dir}`);
}

function unrelatedExecMethod(req) {
  // ok: js-child-process-exec-template
  return db.exec("SELECT " + req.query.col);
}
