window.addEventListener("message", (event) => {
  const element = document.getElementById("output");
  element.innerHTML = event.data; // ruleid: javascript-xss-taint
});
