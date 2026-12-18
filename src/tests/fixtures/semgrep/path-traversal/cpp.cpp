// ruleid-next-line: path-traversal-cpp-hint
std::ifstream(argv[1]);
// ok: path-traversal-cpp-hint
std::ifstream("/srv/data/report.txt");
