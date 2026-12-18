const body = req.body.read(); // ruleid: unbounded-request-stream-read
const safeBody = req.body.read(1024);
