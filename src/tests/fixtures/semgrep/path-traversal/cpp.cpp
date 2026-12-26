// ruleid-next-line: path-traversal-cpp-hint
std::ifstream(argv[1]);
// ok: path-traversal-cpp-hint
std::ifstream("/srv/data/report.txt");

char joined_path[256];
// ruleid-next-line: path-traversal-cpp-format-buffer-hint
snprintf(joined_path, sizeof(joined_path), "/srv/data/%s", argv[1]);
std::ifstream(joined_path);

// ruleid-next-line: path-traversal-cpp-format-buffer-hint
char *user_path = argv[1];
char aliased_path[256];
snprintf(aliased_path, sizeof(aliased_path), "/srv/data/%s", user_path);
std::ifstream(aliased_path);

char cleared_path[256];
argv[1][0] = '\0';
// ok: path-traversal-cpp-format-buffer-hint
snprintf(cleared_path, sizeof(cleared_path), "/srv/data/%s", argv[1]);
std::ifstream(cleared_path);

char fixed_path[256];
// ok: path-traversal-cpp-format-buffer-hint
snprintf(fixed_path, sizeof(fixed_path), "/srv/data/report.txt");
// ok: path-traversal-cpp-hint
std::ifstream(fixed_path);

auto root_path = std::filesystem::path("/srv/data");
auto checked_path = argv[1];
if (std::filesystem::canonical(checked_path).generic_string().rfind(std::filesystem::canonical(root_path).generic_string() + "/", 0) == 0) {
    // ok: path-traversal-cpp-hint
    std::ifstream(checked_path);
}
