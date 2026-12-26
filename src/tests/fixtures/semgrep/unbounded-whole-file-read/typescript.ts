import * as fs from "node:fs";
import { readFileSync } from "node:fs";
const payload = readFileSync(uploadPath); // ruleid: unbounded-whole-file-read
async function loadAsync(uploadPath: string) {
  return await fs.promises.readFile(uploadPath); // ruleid: unbounded-whole-file-read
}
const stream = fs.createReadStream(uploadPath); // ok: unbounded-whole-file-read
