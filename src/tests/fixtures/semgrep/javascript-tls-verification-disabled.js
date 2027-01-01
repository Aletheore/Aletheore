const agent = new https.Agent({ rejectUnauthorized: false }); // ruleid: javascript-tls-verification-disabled
const secureAgent = new https.Agent({ rejectUnauthorized: true }); // ok: javascript-tls-verification-disabled
