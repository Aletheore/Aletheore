const Joi = require("joi");
const schema = Joi.object({
  amount: Joi.number().min(1).required(),  // effect: range amount
});
const plain = {
  amount: 1,  // not an effect
};
