const fs = require("node:fs");
const payload = fs.readFileSync(uploadPath); // ruleid: unbounded-whole-file-read
