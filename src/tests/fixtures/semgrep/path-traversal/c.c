// ruleid-next-line: path-traversal-c-hint
fopen(argv[1], "rb");
// ok: path-traversal-c-hint
fopen("/srv/data/report.txt", "rb");
