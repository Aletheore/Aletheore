import { NextResponse } from "next/server";
export function GET(bag: Bag) {
  if (bag) return NextResponse.json({ ok: false }, { status: 409 });  // effect: status 409
  bag.json({}, { status: 409 });  // not an effect
  return NextResponse.redirect("/login");  // effect: redirect /login
}
