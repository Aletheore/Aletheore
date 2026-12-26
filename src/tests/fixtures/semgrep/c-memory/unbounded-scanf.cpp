#include <cstdio>
#include <cstring>

void read_unbounded(char *destination) {
    char username[12];
    std::scanf("%s", username); // ruleid: c-unbounded-scanf-string
    std::strcat(destination, username); // ruleid: c-buffer-overflow-taint
    std::scanf("%11s", username); // ok: c-unbounded-scanf-string
    std::scanf("%*s"); // ok: c-unbounded-scanf-string
    std::scanf("%%s"); // ok: c-unbounded-scanf-string
}
