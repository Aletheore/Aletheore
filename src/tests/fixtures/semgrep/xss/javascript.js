function render(req, element) {
  element.innerHTML = req.query.name; // ruleid: javascript-xss-taint
}
