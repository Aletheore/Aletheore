import { reply } from "../truth";
export function GET() {
  return reply("/", "GET", { ok: true });
}
