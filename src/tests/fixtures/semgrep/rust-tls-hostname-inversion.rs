struct TlsConfig;

impl TlsConfig {
    fn verify_hostname(&mut self, _enabled: bool) {}
    fn set_verify_hostname(&mut self, _enabled: bool) {}
}

fn passes_accept_invalid_directly(config: &mut TlsConfig, accept_invalid_hostnames: bool) {
    config.set_verify_hostname(accept_invalid_hostnames); // ruleid: rust-tls-hostname-boolean-inversion-hint
}

fn passes_borrowed_setting_directly(config: &mut TlsConfig, accept_invalid_hostnames: &bool) {
    config.verify_hostname(*accept_invalid_hostnames); // ruleid: rust-tls-hostname-boolean-inversion-hint
}

fn passes_inverse(config: &mut TlsConfig, accept_invalid_hostnames: bool) {
    config.set_verify_hostname(!accept_invalid_hostnames); // ok: rust-tls-hostname-boolean-inversion-hint
}

fn uses_a_differently_named_boolean(config: &mut TlsConfig, verify_hostname: bool) {
    config.verify_hostname(verify_hostname); // ok: rust-tls-hostname-boolean-inversion-hint
}
