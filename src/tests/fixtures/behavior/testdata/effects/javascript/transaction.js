const knex = require("knex")({});
async function f(bank) {
  await knex.transaction(async (t) => { await go(t); });  // effect: begin
  bank.transaction(1);  // not an effect
}
