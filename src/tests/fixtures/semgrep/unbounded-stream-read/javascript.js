const body = req.body.read(); // ruleid: unbounded-request-stream-read
const safeBody = req.body.read(1024); // ok: unbounded-request-stream-read
const textBody = await request.text(); // ruleid: unbounded-request-stream-read
const jsonBody = await request.json(); // ruleid: unbounded-request-stream-read
