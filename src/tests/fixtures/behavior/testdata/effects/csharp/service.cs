using System.Net.Mail;
class S { SmtpClient smtp = new SmtpClient("h"); Radio radio;
  void F() {
    smtp.Send(m);  // effect: send email
    radio.Send(m);  // not an effect
  }
}
