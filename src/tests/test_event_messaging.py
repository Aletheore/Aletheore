from aletheore.event_messaging import extract_event_messaging


def scan(tmp_path, name, code):
    (tmp_path / name).write_text(code)
    r = extract_event_messaging(tmp_path)
    return ([(x["destination"], x["operation"]) for x in r["producers"]],
            [(x["destination"], x["operation"]) for x in r["consumers"]])


def test_go_context_first_publish_names_the_subject(tmp_path):
    prod, _ = scan(tmp_path, "main.go", '''package main
import "github.com/nats-io/nats.go/jetstream"
func f(ctx context.Context, js jetstream.JetStream) {
	js.Publish(ctx, "FOO.TEST1", []byte("x"))
}
''')
    assert prod == [("FOO.TEST1", "Publish")]


def test_go_redis_context_first_publish(tmp_path):
    prod, _ = scan(tmp_path, "main.go", '''package main
import "github.com/redis/go-redis/v9"
func f(ctx context.Context, rdb *redis.Client) {
	rdb.Publish(ctx, "test2", "hello")
}
''')
    assert prod == [("test2", "Publish")]


def test_nats_request_is_a_producer(tmp_path):
    prod, _ = scan(tmp_path, "client.py", '''import nats
async def f(client):
    await client.request("orders.inventory.check", b"x", timeout=2.0)
''')
    assert prod == [("orders.inventory.check", "request")]


def test_a_string_constant_in_the_same_file_names_the_destination(tmp_path):
    prod, cons = scan(tmp_path, "app.js", '''const redis = require("redis");
const channel1 = 'chan1nel';
async function f(client) {
  await client.publish(channel1, "hi");
  await client.subscribe(channel1, () => {});
}
''')
    assert prod == [("chan1nel", "publish")] and cons == [("chan1nel", "subscribe")]


def test_a_name_assigned_two_different_strings_is_not_resolved(tmp_path):
    prod, _ = scan(tmp_path, "app.py", '''import redis
topic = "a"
topic = "b"
def f(r):
    r.publish(topic, "x")
''')
    assert prod == []


def test_java_basic_publish_uses_the_routing_key_constant(tmp_path):
    prod, _ = scan(tmp_path, "Send.java", '''import com.rabbitmq.client.Channel;
class Send {
  private final static String QUEUE_NAME = "hello";
  void f(Channel channel) throws Exception {
    channel.basicPublish("", QUEUE_NAME, null, "x".getBytes());
  }
}
''')
    assert prod == [("hello", "basicPublish")]


def test_go_rabbitmq_publish_with_context_uses_the_routing_key(tmp_path):
    prod, _ = scan(tmp_path, "send.go", '''package main
import amqp "github.com/rabbitmq/amqp091-go"
func f(ctx context.Context, ch *amqp.Channel) {
	ch.PublishWithContext(ctx, "", "task_queue", false, false, amqp.Publishing{})
}
''')
    assert prod == [("task_queue", "PublishWithContext")]


def test_a_consumer_tag_or_stream_name_is_not_a_destination(tmp_path):
    _, cons = scan(tmp_path, "receive.rs", '''use rabbitmq_stream_client::Environment;
async fn f(environment: Environment) {
    let mut consumer = environment
        .consumer()
        .name("consumer-1")
        .build("hello")
        .await
        .unwrap();
}
''')
    assert all(op not in {"name", "expect", "set_consumer_tag"} for _, op in cons)
