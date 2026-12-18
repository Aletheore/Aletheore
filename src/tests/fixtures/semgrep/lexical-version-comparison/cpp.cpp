bool lexical = std::string("1.10") < std::string("1.9"); // ruleid: lexical-version-string-comparison
bool semantic = Version("1.10") > Version("1.9");
