element.innerHTML = userInput; // ruleid: raw-html-output
element.textContent = userInput; // ok: raw-html-output
element.innerHTML = ''; // ok: raw-html-output
element.innerHTML = '<p>constant</p>'; // ok: raw-html-output
element.innerHTML = `<p>${userInput}</p>`; // ruleid: raw-html-output
