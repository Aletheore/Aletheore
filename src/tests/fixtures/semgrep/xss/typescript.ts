function render(req: Request, element: HTMLElement) {
  element.innerHTML = req.query.name; // ruleid: javascript-xss-taint
}
