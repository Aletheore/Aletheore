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
