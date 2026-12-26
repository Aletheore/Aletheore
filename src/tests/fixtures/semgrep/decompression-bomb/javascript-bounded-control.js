const MAX_ENTRY_BYTES = 8 * 1024 * 1024;
const MAX_TOTAL_BYTES = 64 * 1024 * 1024;

function safeDestination(entryName, destination) {
  if (entryName.startsWith("/") || entryName.split(/[\\/]/).includes("..")) {
    throw new Error("unsafe archive path");
  }
  return path.join(destination, entryName);
}

async function unpack(archive, entries, destination) {
  let total = 0;
  for (const entry of entries) {
    if (entry.uncompressedSize > MAX_ENTRY_BYTES) throw new Error("entry too large");
    total += entry.uncompressedSize;
    if (total > MAX_TOTAL_BYTES) throw new Error("archive too large");
    await pipeline(archive.openReadStream(entry), fs.createWriteStream(safeDestination(entry.name, destination))); // ok: unbounded-archive-extraction
  }
}

const expanded = inflateSync(compressed, { maxOutputLength: MAX_ENTRY_BYTES }); // ok: unbounded-archive-extraction
