if ("1.10".compareTo("1.9") < 0) { } // ruleid: lexical-version-string-comparison
if (Version.parse("1.10").compareTo(Version.parse("1.9")) > 0) { }
