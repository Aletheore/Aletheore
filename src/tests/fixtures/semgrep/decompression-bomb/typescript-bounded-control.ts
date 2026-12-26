type Entry = { name: string; uncompressedSize: number };
declare function pipeline(source: unknown, destination: unknown): Promise<void>;
declare const path: { join(base: string, name: string): string };
declare const fs: { createWriteStream(name: string): unknown };
const MAX_ENTRY_BYTES = 8 * 1024 * 1024;
const MAX_TOTAL_BYTES = 64 * 1024 * 1024;

function safeDestination(name: string, destination: string): string {
  if (name.startsWith("/") || name.split(/[\\/]/).includes("..")) throw new Error("unsafe archive path");
  return path.join(destination, name);
}

async function unpack(archive: { openReadStream(entry: Entry): unknown }, entries: Entry[], destination: string): Promise<void> {
  let total = 0;
  for (const entry of entries) {
    if (entry.uncompressedSize > MAX_ENTRY_BYTES) throw new Error("entry too large");
    total += entry.uncompressedSize;
    if (total > MAX_TOTAL_BYTES) throw new Error("archive too large");
    await pipeline(archive.openReadStream(entry), fs.createWriteStream(safeDestination(entry.name, destination))); // ok: unbounded-archive-extraction
  }
}

const expanded: Buffer = gunzipSync(compressed, { maxOutputLength: MAX_ENTRY_BYTES }); // ok: unbounded-archive-extraction
