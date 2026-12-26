#include <stdio.h>

void read_unbounded(char *input) {
    char username[12];
    scanf("%s", username); // ruleid: c-unbounded-scanf-string
    fscanf(stdin, "name=%s", username); // ruleid: c-unbounded-scanf-string
    sscanf(input, "%s", username); // ruleid: c-unbounded-scanf-string
    scanf("%11s", username); // ok: c-unbounded-scanf-string
    scanf("%*s"); // ok: c-unbounded-scanf-string
    scanf("%%s"); // ok: c-unbounded-scanf-string
}
