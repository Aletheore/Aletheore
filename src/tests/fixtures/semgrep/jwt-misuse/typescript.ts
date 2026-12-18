const claims = jwt.decode(token, { verify: false }); // ruleid: jwt-verification-disabled
const url = `https://api.example/items?access_token=${token}`; // ruleid: jwt-token-in-url
const headers = { Authorization: `Bearer ${token}` };
