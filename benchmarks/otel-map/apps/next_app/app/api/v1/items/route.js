import { reply } from "../../../../truth";
export function GET() {
  return reply("/api/v1/items", "GET", { items: [] });
}
