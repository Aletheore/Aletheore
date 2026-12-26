int get_value(std::vector<int> values, int index) {
    if (index <= values.size()) { // ruleid: off-by-one-index-upper-bound
        return values[index];
    }
    return 0;
}
int get_safe(std::vector<int> values, int index) { if (index < values.size()) return values[index]; return 0; }
