import org.springframework.mail.javamail.JavaMailSender;
class S { JavaMailSender mail; Radio radio;
  void f() {
    mail.send(msg);  // effect: send email
    radio.send(msg);  // not an effect
  }
}
