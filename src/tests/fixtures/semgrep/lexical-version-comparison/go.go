if "1.10" < "1.9" { // ruleid: lexical-version-string-comparison
    _ = true
}
if semver.Compare("1.10", "1.9") > 0 { }
