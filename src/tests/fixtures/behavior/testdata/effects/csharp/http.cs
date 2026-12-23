using System.Net.Http;
class S { HttpClient client = new HttpClient(); Queue q;
  async Task F() {
    await client.PostAsync("https://x.io/pay", null);  // effect: POST /pay
    await q.PostAsync("x", null);  // not an effect
  }
}
