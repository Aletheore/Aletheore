let result = "";
for (const part of parts) {
  result += part; // ruleid: javascript-quadratic-string-building
}

const chunks = [];
for (const part of parts) chunks.push(part);
const joined = chunks.join("");
