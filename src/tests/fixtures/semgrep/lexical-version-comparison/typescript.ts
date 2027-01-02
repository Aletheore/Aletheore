if ("1.10" < "1.9") { } // ruleid: lexical-version-string-comparison
if (semver("1.10").compare(semver("1.9")) > 0) { }
