import { reply } from "../../../../../truth";
export async function GET(request, { params }) {
  const { id } = await params;
  return reply("/api/v1/items/[id]", "GET", { id });
}
