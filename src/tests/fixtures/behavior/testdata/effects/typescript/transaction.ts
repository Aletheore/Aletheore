import { DataSource } from "typeorm";
export async function f(ds: DataSource, bank: Bank) {
  await ds.transaction(async (m) => { await go(m); });  // effect: begin
  bank.transaction(1);  // not an effect
}
