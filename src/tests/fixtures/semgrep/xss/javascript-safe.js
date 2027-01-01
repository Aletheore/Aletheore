function render(req, element) {
  element.textContent = req.query.name;
}
