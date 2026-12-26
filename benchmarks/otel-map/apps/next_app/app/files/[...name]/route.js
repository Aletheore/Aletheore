import { reply } from "../../../truth";
export async function GET(request, { params }) {
  const { name } = await params;
  return reply("/files/[...name]", "GET", { name });
}
