import MessageUI
func f(vc: UIViewController, radio: Radio) {
  let mail = MFMailComposeViewController()
  vc.present(mail, animated: true)  // effect: send email
  radio.present(1)  // not an effect
}
