function renderFromFragment(element) {
  element.innerHTML = location.hash; // ruleid: javascript-xss-taint
}
