import { reply } from "../../truth";
export function GET() {
  return reply("/health", "GET", { ok: true });
}
