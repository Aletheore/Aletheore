app.get("/a", (req, res) => {
  res.status(404).json({ error: "x" });  // effect: status 404
  res.cookie("sid", "x", { secure: true });  // effect: cookie sid
  res.redirect("/login");  // effect: redirect /login
  bag.cookie("sid");  // not an effect
});
