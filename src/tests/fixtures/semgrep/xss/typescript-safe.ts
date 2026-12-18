function render(req: Request, element: HTMLElement) {
  element.textContent = req.query.name;
}
