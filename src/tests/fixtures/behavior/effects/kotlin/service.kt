import org.springframework.mail.javamail.JavaMailSender
class S(val mail: JavaMailSender, val radio: Radio) {
  fun f() {
    mail.send(msg)  // effect: send email
    radio.send(msg)  // not an effect
  }
}
