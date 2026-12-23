const { SQSClient, SendMessageCommand } = require("@aws-sdk/client-sqs");
const { SNSClient, PublishCommand } = require("@aws-sdk/client-sns");
const sqs = new SQSClient({}); const sns = new SNSClient({});
async function f() {
  await sqs.send(new SendMessageCommand({ QueueUrl: "jobs", MessageBody: "x" }));  // effect: publish jobs
  await sns.send(new PublishCommand({ TopicArn: "alerts", Message: "x" }));  // effect: publish alerts
}
