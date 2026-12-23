const nodemailer = require("nodemailer"); const OpenAI = require("openai");
const mailer = nodemailer.createTransport({}); const ai = new OpenAI();
async function f(robot) {
  await mailer.sendMail({ to: "a" });  // effect: send email
  await ai.chat.completions.create({ model: "m" });  // effect: complete openai
  robot.sendMail("a");  // not an effect
}
