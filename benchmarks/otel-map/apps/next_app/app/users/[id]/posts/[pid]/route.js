import { reply } from "../../../../../truth";
export async function GET(request, { params }) {
  const { id: uid, pid } = await params;
  return reply("/users/[id]/posts/[pid]", "GET", { uid, pid });
}
export async function DELETE(request, { params }) {
  const { id: uid, pid } = await params;
  return reply("/users/[id]/posts/[pid]", "DELETE", { uid, pid });
}
