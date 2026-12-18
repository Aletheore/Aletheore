function renderFromDocument(element: HTMLElement) {
  element.innerHTML = document.referrer; // ruleid: javascript-xss-taint
}
