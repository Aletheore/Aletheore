using MediatR;
class S { IMediator mediator;
  async Task F() {
    await mediator.Publish(new Paid(1));  // effect: publish Paid
  }
}
class H : INotificationHandler<Paid> {  // effect: consume Paid
}
