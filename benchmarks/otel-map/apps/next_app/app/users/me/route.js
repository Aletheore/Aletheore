import { reply } from "../../../truth";
export function GET() {
  return reply("/users/me", "GET", { me: true });
}
