class QuadraticStringBuilding {
    void build(String[] parts) {
        String result = "";
        for (String part : parts) {
            result += part; // ruleid: java-quadratic-string-building
        }

        StringBuilder builder = new StringBuilder();
        for (String part : parts) builder.append(part);
    }

    void count(String[] parts) {
        int offset = 0;
        for (int i = 0; i < parts.length; i++) {
            offset += i; // numeric += must stay quiet
        }
    }
}
