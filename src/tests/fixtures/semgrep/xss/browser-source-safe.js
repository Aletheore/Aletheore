function renderFromFragment(element) {
  element.textContent = window.location.search;
}
function renderSanitizedFullUrl(element) {
  element.innerHTML = DOMPurify.sanitize(window.location.href); // ok: javascript-xss-taint
}
