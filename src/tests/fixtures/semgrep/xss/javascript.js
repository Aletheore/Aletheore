function render(req, element) {
  element.innerHTML = req.query.name; // ruleid: javascript-xss-taint
}

function koaRender(ctx, element) {
  // ruleid-next-line: javascript-xss-taint
  element.innerHTML = ctx.query.message;
  // ok: javascript-xss-taint
  element.textContent = "fixed";
}
