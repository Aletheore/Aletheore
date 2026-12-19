archive.extractAllTo(destination); // ruleid: unbounded-archive-extraction
const expanded: Buffer = gunzipSync(compressed); // ruleid: unbounded-archive-extraction
