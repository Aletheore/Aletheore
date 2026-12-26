function writeUntrustedDocument(req: Request) {
  document.write(req.query.html); // ruleid: javascript-xss-taint
}

function writeSanitizedDocument(req: Request) {
  document.write(DOMPurify.sanitize(req.query.html)); // ok: javascript-xss-taint
}

function renderUntrustedReactHtml(req: Request) {
  return <section dangerouslySetInnerHTML={{ __html: req.query.html }} />; // ruleid: javascript-xss-taint
}

function renderSanitizedReactHtml(req: Request) {
  return <section dangerouslySetInnerHTML={{ __html: DOMPurify.sanitize(req.query.html) }} />; // ok: javascript-xss-taint
}
