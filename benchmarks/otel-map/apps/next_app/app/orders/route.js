import { reply } from "../../truth";
export function POST() {
  return reply("/orders", "POST", { created: true }, 201);
}
