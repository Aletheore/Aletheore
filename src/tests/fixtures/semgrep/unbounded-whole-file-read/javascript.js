const fs = require("node:fs");
const payload = fs.readFileSync(uploadPath); // ruleid: unbounded-whole-file-read
async function loadAsync(uploadPath) {
  return await fs.promises.readFile(uploadPath); // ruleid: unbounded-whole-file-read
}
const stream = fs.createReadStream(uploadPath); // ok: unbounded-whole-file-read
