const key = userName.toLocaleLowerCase(); // ruleid: locale-dependent-comparison
const label = a.localeCompare(b); // ruleid: locale-dependent-comparison
const stable = userName.toLocaleLowerCase("en-US");
const stableCompare = a.localeCompare(b, "en-US");
