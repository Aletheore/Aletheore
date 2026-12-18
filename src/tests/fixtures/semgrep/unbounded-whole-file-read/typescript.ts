import { readFileSync } from "node:fs";
const payload = readFileSync(uploadPath); // ruleid: unbounded-whole-file-read
