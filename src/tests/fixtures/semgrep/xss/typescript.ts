function render(req: Request, element: HTMLElement) {
  element.innerHTML = req.query.name; // ruleid: javascript-xss-taint
}

function koaRender(ctx: KoaContext, element: HTMLElement) {
  // ruleid-next-line: javascript-xss-taint
  element.innerHTML = ctx.params.message;
  // ok: javascript-xss-taint
  element.textContent = "fixed";
}
