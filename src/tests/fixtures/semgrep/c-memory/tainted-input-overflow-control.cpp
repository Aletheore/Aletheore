#include <cstring>

class Reader {
public:
    void read(char *buffer, int size) { if (size > 0) buffer[0] = 'x'; }
};

void copy_project_reader_input(char *destination) {
    char input[256];
    Reader reader;
    reader.read(input, sizeof(input));
    std::strcat(destination, input); // ok: c-buffer-overflow-taint
}

void copy_namespaced_reads_safely(FILE *stream) {
    char input[256];
    char destination[512];
    std::fgets(input, sizeof(input), stream);
    std::snprintf(destination, sizeof(destination), "%s", input); // ok: c-buffer-overflow-taint
    std::fread(input, 1, sizeof(input), stream);
    std::snprintf(destination, sizeof(destination), "%s", input); // ok: c-buffer-overflow-taint
}
