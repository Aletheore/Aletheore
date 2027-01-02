use lettre::{SmtpTransport, Transport};
fn f(mailer: SmtpTransport, radio: Radio) {
    mailer.send(&email);  // effect: send email
    radio.send(&email);  // not an effect
}
