import axios from "axios";
export async function f(client: Queue) {
  await axios.post("https://x.io/pay", {}, { timeout: 5000 });  // effect: POST /pay
  client.post("job");  // not an effect
}
