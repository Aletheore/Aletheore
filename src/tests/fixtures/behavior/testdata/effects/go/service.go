package a

import "net/smtp"
func f(radio Radio) {
	smtp.SendMail("h:25", nil, "a", to, msg)  // effect: send email
	radio.SendMail("a")  // not an effect
}
