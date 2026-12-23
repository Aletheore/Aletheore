import Stripe from "stripe"; import twilio from "twilio";
const stripe = new Stripe("k"); const sms = twilio("a", "b");
export async function f(shop: Shop) {
  await stripe.charges.create({ amount: 1 });  // effect: charge stripe
  await sms.messages.create({ to: "1" });  // effect: send sms
  shop.charges.create({});  // not an effect
}
