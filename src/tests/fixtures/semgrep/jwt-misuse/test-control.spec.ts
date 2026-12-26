// A fake token in a unit test is not an application credential leak.
const testUrl = "https://api.example/items?access_token=fake-test-token"; // ok: jwt-token-in-url
