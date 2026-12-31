def f(radio)
  UserMailer.welcome(1).deliver_later  # effect: send email
  radio.welcome(1).deliver  # not an effect
end
