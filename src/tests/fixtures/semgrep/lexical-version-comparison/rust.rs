if "1.10" < "1.9" { } // ruleid: lexical-version-string-comparison
if Version::parse("1.10")? > Version::parse("1.9")? { }
