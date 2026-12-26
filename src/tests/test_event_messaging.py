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


def _event_messaging(*, checked: bool, links: list) -> dict:
    return {
        "checked": checked,
        "brokers": [],
        "producers": [],
        "consumers": [],
        "links": links,
        "asyncapi_contracts": [],
        "contract_links": [],
        "asyncapi_coverage": {},
        "coverage": {},
    }


def _write_air_json(repo, repository):
    import json

    from tests.air_fixtures import minimal_air_evidence

    evidence = minimal_air_evidence()
    evidence["repository"] = {**evidence["repository"], **repository}
    meta = repo / ".aletheore"
    meta.mkdir(parents=True, exist_ok=True)
    (meta / "air.json").write_text(json.dumps(evidence))


def test_messaging_cli_lists_producer_and_consumer_locations(tmp_path):
    from typer.testing import CliRunner

    from aletheore.cli import app

    _write_air_json(
        tmp_path,
        {
            "event_messaging": _event_messaging(
                checked=True,
                links=[
                    {
                        "broker": "kafka",
                        "destination": "orders",
                        "producers": [
                            {"file": "src/orders.py", "line": 42, "symbol": "publish_order"},
                            {"file": "src/orders.py", "line": 58, "symbol": ""},
                        ],
                        "consumers": [
                            {"file": "src/worker.py", "line": 17, "symbol": None},
                        ],
                    }
                ],
            )
        },
    )
    result = CliRunner().invoke(app, ["messaging", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines() == [
        "1 statically matched producer/consumer destination(s)",
        "kafka:orders (2 producer(s), 1 consumer(s))",
        "  producer src/orders.py:42 (publish_order)",
        "  producer src/orders.py:58",
        "  consumer src/worker.py:17",
    ]


def test_messaging_cli_reports_unchecked_when_missing_or_false(tmp_path):
    from typer.testing import CliRunner

    from aletheore.cli import app

    runner = CliRunner()
    for repository in ({}, {"event_messaging": _event_messaging(checked=False, links=[])}):
        _write_air_json(tmp_path, repository)
        result = runner.invoke(app, ["messaging", str(tmp_path)])
        assert result.exit_code == 0, result.output
        assert "not checked" in result.stdout
        assert "aletheore scan" in result.stdout
        assert "destination(s)" not in result.stdout


def test_messaging_cli_json_output_unchanged(tmp_path):
    import json

    from typer.testing import CliRunner

    from aletheore.cli import app

    event_messaging = _event_messaging(
        checked=True,
        links=[
            {
                "broker": "kafka",
                "destination": "orders",
                "producers": [{"file": "src/orders.py", "line": 42, "symbol": "publish_order"}],
                "consumers": [{"file": "src/worker.py", "line": 17, "symbol": None}],
            }
        ],
    )
    _write_air_json(tmp_path, {"event_messaging": event_messaging})
    result = CliRunner().invoke(app, ["messaging", str(tmp_path), "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == event_messaging


def test_concurrent_extract_event_messaging_does_not_clobber_constants(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    repos = []
    for i in range(6):
        repo = tmp_path / f"repo_{i}"
        repo.mkdir()
        (repo / "pub.py").write_text(
            f'import redis\nTOPIC = "chan_{i}"\ndef send(r):\n    r.publish(TOPIC, "hi")\n',
            encoding="utf-8",
        )
        repos.append((i, repo))

    def check(item):
        idx, repo = item
        for _ in range(10):
            res = extract_event_messaging(repo)
            assert [p["destination"] for p in res["producers"]] == [f"chan_{idx}"]

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(check, repos))
