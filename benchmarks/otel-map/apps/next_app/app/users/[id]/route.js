import { reply } from "../../../truth";
export async function GET(request, { params }) {
  const { id } = await params;
  return reply("/users/[id]", "GET", { id });
}
