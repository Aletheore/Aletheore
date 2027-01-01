function renderFromDocument(element: HTMLElement) {
  element.innerHTML = document.referrer; // ruleid: javascript-xss-taint
}
function renderFromFullUrl(element: HTMLElement) {
  element.innerHTML = location.href; // ruleid: javascript-xss-taint
}
