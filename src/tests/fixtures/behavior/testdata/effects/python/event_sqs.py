import boto3
sqs = boto3.client("sqs")
sns = boto3.client("sns")
bus = boto3.client("events")
def f():
    sqs.send_message(QueueUrl="jobs", MessageBody="x")  # effect: publish jobs
    sns.publish(TopicArn="alerts", Message="x")  # effect: publish alerts
    bus.put_events(Entries=[{"EventBusName": "main", "DetailType": "Paid"}])  # effect: publish main
