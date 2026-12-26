function renderFromFragment(element) {
  element.innerHTML = location.hash; // ruleid: javascript-xss-taint
}
function renderFromFullUrl(element) {
  element.innerHTML = window.location.href; // ruleid: javascript-xss-taint
}
