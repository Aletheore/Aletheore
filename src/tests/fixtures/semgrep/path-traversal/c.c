// ruleid-next-line: path-traversal-c-hint
fopen(argv[1], "rb");
// ok: path-traversal-c-hint
fopen("/srv/data/report.txt", "rb");

char joined_path[256];
// ruleid-next-line: path-traversal-c-format-buffer-hint
snprintf(joined_path, sizeof(joined_path), "/srv/data/%s", argv[1]);
fopen(joined_path, "rb");

// ruleid-next-line: path-traversal-c-format-buffer-hint
char *user_path = argv[1];
char aliased_path[256];
snprintf(aliased_path, sizeof(aliased_path), "/srv/data/%s", user_path);
fopen(aliased_path, "rb");

char cleared_path[256];
argv[1][0] = '\0';
// ok: path-traversal-c-format-buffer-hint
snprintf(cleared_path, sizeof(cleared_path), "/srv/data/%s", argv[1]);
fopen(cleared_path, "rb");

char fixed_path[256];
// ok: path-traversal-c-format-buffer-hint
snprintf(fixed_path, sizeof(fixed_path), "/srv/data/report.txt");
// ok: path-traversal-c-hint
fopen(fixed_path, "rb");

char *root_path = "/srv/data";
char resolved_path[4096];
if (realpath(argv[1], resolved_path) != NULL && strncmp(resolved_path, root_path, strlen(root_path)) == 0 && resolved_path[strlen(root_path)] == '/') {
    // ok: path-traversal-c-hint
    fopen(resolved_path, "rb");
}
