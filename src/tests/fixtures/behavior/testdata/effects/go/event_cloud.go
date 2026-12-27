package a

import ("cloud.google.com/go/pubsub"; "github.com/aws/aws-sdk-go-v2/service/sqs"; mqtt "github.com/eclipse/paho.mqtt.golang")
func f(ps *pubsub.Client, q *sqs.Client, m mqtt.Client) {
	ps.Topic("orders").Publish(ctx, &pubsub.Message{})  // effect: publish orders
	q.SendMessage(ctx, &sqs.SendMessageInput{QueueUrl: aws.String("jobs")})  // effect: publish jobs
	m.Publish("sensors/1", 0, false, "x")  // effect: publish sensors/1
}
