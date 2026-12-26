const claims = jwt.decode(token, { verify: false }); // ruleid: jwt-verification-disabled
const url = `https://api.example/items?access_token=${token}`; // ruleid: jwt-token-in-url
const verified = jwt.verify(token, publicKey); // ok: jwt-verification-disabled
const headers = { Authorization: `Bearer ${token}` }; // ok: jwt-token-in-url
