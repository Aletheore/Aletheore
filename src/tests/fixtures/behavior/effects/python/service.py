import smtplib, stripe
def f(robot):
    smtplib.SMTP("h").sendmail("a", "b", "c")  # effect: send email
    stripe.Charge.create(amount=1)  # effect: charge stripe
    robot.sendmail("a")  # not an effect
