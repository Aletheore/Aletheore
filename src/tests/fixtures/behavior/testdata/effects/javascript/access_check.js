const rateLimit = require("express-rate-limit"); const cors = require("cors");
app.use(rateLimit({ max: 5 }));  // effect: rate_limit 5
app.use(cors({ origin: "*" }));  // effect: cors *
function f(req, res, doc) {
  if (!req.user.isAdmin) return res.sendStatus(403);  // effect: role isAdmin
  if (doc.isEmpty) return;  // not an effect
}
