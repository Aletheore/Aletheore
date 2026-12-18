function renderFromDocument(element: HTMLElement) {
  element.textContent = document.URL;
}
function renderSanitizedFullUrl(element: HTMLElement) {
  element.innerHTML = DOMPurify.sanitize(document.location.href); // ok: javascript-xss-taint
}
