const fs = require("node:fs");
const path = require("node:path");

function unpack(entries, destination) {
  for (const entry of entries) {
    const output = path.join(destination, entry.entryName);
    fs.createWriteStream(output); // ruleid: javascript-archive-path-traversal
  }
}

fs.createWriteStream(path.join(destination, "manifest.json"));

function unpackWithGeneratedNames(entries, destination) {
  entries.forEach((entry, index) => {
    const output = path.join(destination, `member-${index}.bin`);
    fs.createWriteStream(output); // ok: javascript-archive-path-traversal
  });
}

function unpackWithMemberBasename(entries, destination) {
  for (const entry of entries) {
    const output = path.join(destination, path.basename(entry.entryName));
    fs.createWriteStream(output); // ruleid: javascript-archive-path-traversal
  }
}

function unpackWithPosixNameOnWindows(entries, destination) {
  for (const entry of entries) {
    const output = path.join(destination, path.posix.basename(entry.entryName));
    fs.createWriteStream(output); // ruleid: javascript-archive-path-traversal
  }
}
