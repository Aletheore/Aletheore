class FrameOptions {
    void insecure(HttpSecurity http) throws Exception {
        http.headers().frameOptions().disable(); // ruleid: x-frame-options-protection-disabled
    }

    void secure(HttpSecurity http) throws Exception {
        http.headers().frameOptions().sameOrigin(); // ok: x-frame-options-protection-disabled
    }
}
