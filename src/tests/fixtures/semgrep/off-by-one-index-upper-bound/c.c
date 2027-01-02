int get_value(int *values, int index, int length) {
    if (index <= length) { // ruleid: off-by-one-index-upper-bound
        return values[index];
    }
    return 0;
}
int get_safe(int *values, int index, int length) { if (index < length) return values[index]; return 0; }
