import { PrismaClient } from "@prisma/client";
const prisma = new PrismaClient();
export async function f(shop: Shop) {
  await prisma.order.create({ data: {} });  // effect: write order
  await prisma.user.findMany();  // effect: read user
  await prisma.cart.delete({ where: { id: 1 } });  // effect: delete cart
  shop.order.create({});  // not an effect
}
