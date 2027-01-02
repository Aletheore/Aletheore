async function load() {
  fs.readFileSync(path); // ruleid: javascript-blocking-call-in-async
  child_process.execSync("tool"); // ruleid: javascript-blocking-call-in-async
  await fs.promises.readFile(path);
}
