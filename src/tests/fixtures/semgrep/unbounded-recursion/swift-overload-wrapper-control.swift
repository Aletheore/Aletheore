struct OverloadWrapperControl {
    // ok: swift-unbounded-recursion
    static func parse(_ input: String) {
        parse(depth: input.count)
    }

    static func parse(depth: Int) {}
}
