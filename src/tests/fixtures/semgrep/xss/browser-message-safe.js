window.addEventListener("message", (event) => {
  const element = document.getElementById("output");
  element.innerHTML = DOMPurify.sanitize(event.data); // ok: javascript-xss-taint
});

const record = { data: "fixed" };
document.getElementById("output").innerHTML = record.data; // ok: javascript-xss-taint
