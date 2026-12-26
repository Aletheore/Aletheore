int lexical = strcmp("1.10", "1.9") < 0; // ruleid: lexical-version-string-comparison
int semantic = compare_versions("1.10", "1.9") > 0;
