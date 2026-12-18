const fs = require("node:fs");
const path = require("node:path");

function unpack(entries, destination) {
  for (const entry of entries) {
    const output = path.join(destination, entry.entryName);
    fs.createWriteStream(output); // ruleid: javascript-archive-path-traversal
  }
}

fs.createWriteStream(path.join(destination, "manifest.json"));
