require "bunny"
def f(sock)
  ch = Bunny.new.start.create_channel
  ch.default_exchange.publish("x", routing_key: "jobs")  # effect: publish jobs
  SendReportJob.perform_later(1)  # effect: publish SendReportJob
  ActiveSupport::Notifications.instrument("paid")  # effect: publish paid
  sock.publish("x", routing_key: "jobs")  # not an effect
end
