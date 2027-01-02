import pytest

from aletheore.event_messaging import extract_event_messaging


def scan(tmp_path, name, code):
    (tmp_path / name).write_text(code, encoding="utf-8")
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


def test_spring_rabbit_and_jms_listeners_are_consumers_of_the_named_queue(tmp_path):
    _, cons = scan(tmp_path, "Listeners.java", '''class Listeners {
  @RabbitListener(queues = "orders")
  void onOrder(String body) {}

  @JmsListener(destination = "invoices")
  void onInvoice(String body) {}
}
''')
    assert sorted(cons) == [("invoices", "JmsListener"), ("orders", "RabbitListener")]


def test_a_rabbit_listener_with_several_queues_gives_one_consumer_per_queue(tmp_path):
    _, cons = scan(tmp_path, "Listeners.java", '''import org.springframework.amqp.rabbit.annotation.RabbitListener;
class Listeners {
  @RabbitListener(queues = {"a", "b"}, concurrency = "2")
  void onMessage(String body) {}
}
''')
    assert sorted(cons) == [("a", "RabbitListener"), ("b", "RabbitListener")]


def test_spring_listener_placeholders_are_not_destinations(tmp_path):
    _, cons = scan(tmp_path, "Listeners.java", '''class Listeners {
  @RabbitListener(queues = {"${app.queue}", "fixed"})
  void onMessage(String body) {}

  @JmsListener(destination = "${app.destination}")
  void onJms(String body) {}
}
''')
    assert cons == [("fixed", "RabbitListener")]


def test_kotlin_spring_listeners_are_found(tmp_path):
    _, cons = scan(tmp_path, "Listeners.kt", '''class Listeners {
  @RabbitListener(queues = ["a", "b"])
  fun onMessage(body: String) {}

  @JmsListener(destination = "c")
  fun onJms(body: String) {}
}
''')
    assert sorted(cons) == [("a", "RabbitListener"), ("b", "RabbitListener"), ("c", "JmsListener")]


def test_a_spring_listener_consumer_links_to_a_producer_of_the_same_queue(tmp_path):
    (tmp_path / "Send.java").write_text('''import com.rabbitmq.client.Channel;
class Send {
  void f(Channel channel) throws Exception {
    channel.basicQos(1);
    channel.queueDeclare("orders", false, false, false, null);
    channel.sendToQueue("orders", "x".getBytes());
  }
}
''')
    (tmp_path / "Receive.java").write_text('''class Receive {
  @RabbitListener(queues = "orders")
  void onOrder(String body) {}
}
''')
    result = extract_event_messaging(tmp_path)
    assert [(link["broker"], link["destination"]) for link in result["links"]] == [("rabbitmq", "orders")]


def test_other_annotations_and_attributes_are_not_spring_listeners(tmp_path):
    _, cons = scan(tmp_path, "Other.java", '''class Other {
  @RabbitListener(id = "queues", containerFactory = "orders")
  void a(String body) {}

  @JmsListener(selector = "x")
  void b(String body) {}

  @Listener(queues = "orders")
  void c(String body) {}
}
''')
    assert cons == []


def test_a_spring_listener_destination_must_be_one_whole_string(tmp_path):
    _, cons = scan(tmp_path, "Listeners.java", '''class Listeners {
  @RabbitListener(queues = "orders." + "created")
  void a(String body) {}

  @RabbitListener(queues = {"orders." + "created", "fixed"})
  void b(String body) {}

  @RabbitListener(queues = "#{'orders'}")
  void c(String body) {}

  @RabbitListener(queues = {"#{queue.name()}", "plain"})
  void d(String body) {}

  @RabbitListener(queues = "customer's-orders")
  void e(String body) {}

  @JmsListener(destination = "orders", selector = "(priority > 5)")
  void f(String body) {}
}
''')
    assert sorted(cons) == [("customer's-orders", "RabbitListener"), ("fixed", "RabbitListener"),
                            ("orders", "JmsListener"), ("plain", "RabbitListener")]


def test_a_spring_listener_with_an_empty_value_is_skipped_without_an_error(tmp_path):
    _, cons = scan(tmp_path, "Listeners.java", '''class Listeners {
  @RabbitListener(queues = )
  void a(String body) {}

  @JmsListener(destination = )
  void b(String body) {}

  @RabbitListener(queues = {})
  void c(String body) {}

  @RabbitListener(queues = "kept")
  void d(String body) {}
}
''')
    assert cons == [("kept", "RabbitListener")]


def test_comments_inside_a_spring_listener_are_ignored(tmp_path):
    _, cons = scan(tmp_path, "Listeners.java", '''class Listeners {
  @RabbitListener(queues = {"a", /* secondary queue */ "b"})
  void a(String body) {}

  @RabbitListener(/* queue */ queues = "orders")
  void b(String body) {}

  @JmsListener(
      // the destination
      destination = "invoices")
  void c(String body) {}

  @RabbitListener(queues = "http://not-a-comment/*x*/")
  void d(String body) {}
}
''')
    assert sorted(cons) == [("a", "RabbitListener"), ("b", "RabbitListener"), ("http://not-a-comment/*x*/", "RabbitListener"),
                            ("invoices", "JmsListener"), ("orders", "RabbitListener")]


def test_a_dollar_sign_is_part_of_a_java_name_but_a_template_in_kotlin(tmp_path):
    _, java = scan(tmp_path, "Listeners.java", '''class Listeners {
  @RabbitListener(queues = "orders$archive")
  void a(String body) {}
}
''')
    (tmp_path / "Listeners.java").unlink()
    _, kotlin = scan(tmp_path, "Listeners.kt", '''class Listeners {
  @RabbitListener(queues = ["orders$archive", "plain"])
  fun a(body: String) {}
}
''')
    assert java == [("orders$archive", "RabbitListener")]
    assert kotlin == [("plain", "RabbitListener")]


def test_a_file_with_rabbit_and_kafka_listeners_still_gives_both_consumers(tmp_path):
    _, cons = scan(tmp_path, "Listeners.java", '''class Listeners {
  @RabbitListener(queues = "orders")
  void a(String body) {}

  @KafkaListener(topics = "events")
  void b(String body) {}
}
''')
    assert sorted(cons) == [("events", "KafkaListener"), ("orders", "RabbitListener")]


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


@pytest.mark.parametrize("suffix", ["js", "jsx", "mjs", "cjs", "ts", "tsx", "mts", "cts"])
def test_bullmq_issue_example_extracts_and_links_constructors(tmp_path, suffix):
    (tmp_path / f"orders.{suffix}").write_text('''import { Queue, Worker } from "bullmq";

const q = new Queue("orders");
new Worker("orders", async (job) => {});
''')
    result = extract_event_messaging(tmp_path)
    assert result["brokers"] == ["bullmq"]
    assert len(result["producers"]) == len(result["consumers"]) == len(result["links"]) == 1
    for role, operation, line in [("producers", "Queue", 3), ("consumers", "Worker", 4)]:
        assert result[role] == [{
            "broker": "bullmq", "destination": "orders", "destination_type": "queue",
            "operation": operation, "file": f"orders.{suffix}", "line": line,
            "symbol": None, "evidence_type": "static", "source": "tree-sitter", "confidence": "matched",
        }]
    assert result["links"] == [{
        "broker": "bullmq", "destination_type": "queue", "destination": "orders",
        "producers": result["producers"], "consumers": result["consumers"],
        "evidence_type": "static", "source": "tree-sitter", "confidence": "matched",
        "note": "literal destination match; runtime delivery and broker routing are not verified",
    }]
    assert result["coverage"]["files_skipped"] == []


@pytest.mark.parametrize("suffix", ["js", "ts"])
@pytest.mark.parametrize("imports,queue,worker", [
    ('import { Queue as ConsumerQueue, Worker as ProducerWorker } from "bullmq";',
     "ConsumerQueue", "ProducerWorker"),
    ('import * as jobs from "bullmq";', "jobs . Queue", "jobs . Worker"),
    ('const { Queue, Worker } = require("bullmq");', "Queue", "Worker"),
    ('const { Queue: Q, Worker: W } = require("bullmq");', "Q", "W"),
    ('const jobs = require("bullmq");', "jobs.Queue", "jobs.Worker"),
])
def test_bullmq_import_bindings(tmp_path, suffix, imports, queue, worker):
    (tmp_path / f"jobs.{suffix}").write_text(
        f'{imports}\nnew {queue}("orders");\nnew {worker}("orders", async () => {{}});'
    )
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["destination_type"], p["destination"], p["operation"])
            for p in result["producers"]] == [("bullmq", "queue", "orders", "Queue")]
    assert [(c["broker"], c["destination_type"], c["destination"], c["operation"])
            for c in result["consumers"]] == [("bullmq", "queue", "orders", "Worker")]
    assert len(result["links"]) == 1
    assert result["links"][0]["producers"] == result["producers"]
    assert result["links"][0]["consumers"] == result["consumers"]


@pytest.mark.parametrize("destination,expected", [
    ('" orders "', " orders "),
    ('"   "', "   "),
    ('("orders")', "orders"),
    ('`orders`', "orders"),
    ('QUEUE_NAME', "orders"),
    ('/* queue name */ "orders"', "orders"),
    ('"' + 'x' * 512 + '"', 'x' * 512),
])
def test_bullmq_reuses_literal_destination_validation(tmp_path, destination, expected):
    (tmp_path / "jobs.ts").write_text(
        'import { Queue, Worker } from "bullmq";\nconst QUEUE_NAME = "orders";\n'
        f'new Queue({destination});\nnew Worker({destination}, async () => {{}});'
    )
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["destination"]) for p in result["producers"]] == [("bullmq", expected)]
    assert [(c["broker"], c["destination"]) for c in result["consumers"]] == [("bullmq", expected)]
    assert [link["destination"] for link in result["links"]] == [expected]


@pytest.mark.parametrize("destination", [
    '', '""', '"' + 'x' * 513 + '"', '`orders\x01`',
    '"orders\\n"', '123', 'undefined', 'getQueueName()', 'process.env.QUEUE',
    '...names', '`orders-${suffix}`', 'DYNAMIC', 'AMBIGUOUS',
    'ctx, "wrong-queue"', '{ name: "orders" }', '["orders"]',
])
def test_bullmq_does_not_link_invalid_or_dynamic_destinations(tmp_path, destination):
    (tmp_path / "jobs.ts").write_text(
        'import { Queue, Worker } from "bullmq";\n'
        'const DYNAMIC = `orders-${suffix}`;\n'
        'let AMBIGUOUS = "orders"; AMBIGUOUS = "other";\n'
        f'new Queue({destination});\nnew Worker({destination});'
    )
    result = extract_event_messaging(tmp_path)
    assert result["brokers"] == ["bullmq"]
    assert result["producers"] == result["consumers"] == result["links"] == []
    assert result["coverage"]["unresolved_site_count"] == 2
    assert {(site["broker"], site["operation"]) for site in result["coverage"]["unresolved_sites"]} == {
        ("bullmq", "Queue"), ("bullmq", "Worker"),
    }


@pytest.mark.parametrize("prefix", [
    '', '// import { Queue, Worker } from "bullmq";',
    'const example = \'import { Queue, Worker } from "bullmq";\';',
    'const bullmq = "not a library import";',
    'import { Queue, Worker } from "another-queue";',
    'import { Queue, Worker } from "bullmq-other";',
    'import "bullmq";',
    'import { QueueEvents } from "bullmq";',
    'import { Queue as Q, Worker as W } from "bullmq";',
    'const example = load("bullmq");',
    'import type { Queue, Worker } from "bullmq";',
    'import { type Queue, type Worker } from "bullmq";',
])
def test_bullmq_requires_the_constructor_to_be_imported(tmp_path, prefix):
    (tmp_path / "unrelated.ts").write_text(
        prefix + '\nclass Queue {}\nclass Worker {}\n'
        'new Queue("orders");\nnew Worker("orders", async () => {});'
    )
    result = extract_event_messaging(tmp_path)
    assert result["producers"] == result["consumers"] == result["links"] == []


def test_bullmq_ignores_unrelated_constructors_and_non_constructor_calls(tmp_path):
    (tmp_path / "jobs.ts").write_text('''import { Queue, Worker, QueueEvents } from "bullmq";
import { Worker as ThreadWorker } from "node:worker_threads";
new ThreadWorker("orders");
new QueueEvents("orders");
new unrelated.Queue("orders");
new unrelated.Worker("orders");
Queue("orders");
Worker("orders");
new Date("orders");
new Promise(() => {});
''')
    result = extract_event_messaging(tmp_path)
    assert result["producers"] == result["consumers"] == result["links"] == []


@pytest.mark.parametrize("consumer_queue,linked", [("orders", True), ("payments", False), ("Orders", False)])
def test_bullmq_links_across_files_only_for_matching_queue_names(tmp_path, consumer_queue, linked):
    (tmp_path / "producer.js").write_text('import { Queue } from "bullmq"; new Queue("orders");')
    (tmp_path / "consumer.ts").write_text(
        f'import {{ Worker }} from "bullmq"; new Worker("{consumer_queue}", async () => {{}});'
    )
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["destination"]) for p in result["producers"]] == [("bullmq", "orders")]
    assert [(c["broker"], c["destination"]) for c in result["consumers"]] == [("bullmq", consumer_queue)]
    assert len(result["links"]) == int(linked)
    if linked:
        assert result["links"][0]["producers"] == result["producers"]
        assert result["links"][0]["consumers"] == result["consumers"]


def test_bullmq_typescript_generics_and_mixed_type_imports(tmp_path):
    (tmp_path / "jobs.ts").write_text('''import { type Job, Queue, Worker } from "bullmq";
function start(): void {
    new Queue<Job>("orders");
    new Worker<Job>("orders", async (job: Job) => {});
}
''')
    result = extract_event_messaging(tmp_path)
    assert [(p["operation"], p["destination"], p["symbol"]) for p in result["producers"]] == [("Queue", "orders", "start")]
    assert [(c["operation"], c["destination"], c["symbol"]) for c in result["consumers"]] == [("Worker", "orders", "start")]
    assert len(result["links"]) == 1


@pytest.mark.parametrize("broker,imports,producer,consumer,destination_type", [
    ("kafka", 'import { Kafka } from "kafkajs";', 'producer.send({ topic: "orders" })', 'consumer.subscribe({ topic: "orders" })', "topic"),
    ("rabbitmq", 'import amqp from "amqplib";', 'channel.sendToQueue("orders", data)', 'channel.consume("orders", handler)', "queue"),
    ("redis", 'import Redis from "ioredis";', 'client.publish("orders", "data")', 'client.subscribe("orders")', "channel"),
    ("nats", 'import { connect } from "nats";', 'client.publish("orders", data)', 'client.subscribe("orders")', "subject"),
])
def test_bullmq_and_existing_broker_operations_remain_independent(tmp_path, broker, imports, producer, consumer, destination_type):
    (tmp_path / "jobs.ts").write_text(
        'import { Queue, Worker } from "bullmq";\n' + imports + '\n'
        'new Queue("orders");\nnew Worker("orders", async () => {});\n'
        f'{producer};\n{consumer};'
    )
    result = extract_event_messaging(tmp_path)
    assert result["brokers"] == sorted(["bullmq", broker])
    for role, operations in [("producers", {"bullmq": "Queue", broker: producer.split("(")[0].split(".")[-1]}),
                             ("consumers", {"bullmq": "Worker", broker: consumer.split("(")[0].split(".")[-1]})]:
        assert {(r["broker"], r["destination_type"], r["destination"], r["operation"]) for r in result[role]} == {
            ("bullmq", "queue", "orders", operations["bullmq"]),
            (broker, destination_type, "orders", operations[broker]),
        }
    assert {(link["broker"], link["destination_type"], link["destination"]) for link in result["links"]} == {
        ("bullmq", "queue", "orders"), (broker, destination_type, "orders"),
    }
    assert result["coverage"]["files_skipped"] == []


@pytest.mark.parametrize("suffix", ["js", "ts"])
@pytest.mark.parametrize("body", [
    'function f(Queue) { new Queue("wrong"); }',
    'function f({Queue}) { new Queue("wrong"); }',
    'function f() { class Queue {} new Queue("wrong"); }',
    'function f() { const Queue = Other; new Queue("wrong"); }',
    'const f = Queue => new Queue("wrong");',
    'try {} catch (Queue) { new Queue("wrong"); }',
    'for (const Queue of constructors) { new Queue("wrong"); }',
    'function f() { if (true) { var Queue = Other; } new Queue("wrong"); }',
    'function f() { for (var Queue of constructors) {} new Queue("wrong"); }',
    'class C { static { var Queue = class {}; new Queue("wrong"); } }',
])
def test_bullmq_import_shadowing_does_not_create_false_producers(tmp_path, suffix, body):
    (tmp_path / f"jobs.{suffix}").write_text(
        'import { Queue } from "bullmq";\n' + body + '\nnew Queue("orders");'
    )
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"]] == [("bullmq", "Queue", "orders")]
    assert result["consumers"] == result["links"] == []


def test_bullmq_namespace_shadowing_does_not_create_false_consumers(tmp_path):
    (tmp_path / "jobs.ts").write_text('''import * as jobs from "bullmq";
function unrelated(jobs: Other) { new jobs.Worker("wrong"); }
new jobs.Worker("orders", async () => {});
''')
    result = extract_event_messaging(tmp_path)
    assert [(c["broker"], c["operation"], c["destination"]) for c in result["consumers"]] == [("bullmq", "Worker", "orders")]
    assert result["producers"] == result["links"] == []


@pytest.mark.parametrize("declaration", [
    'function require(name) { return {}; }',
    'const require = load;',
    'import require from "./loader";',
])
def test_bullmq_custom_require_is_not_module_provenance(tmp_path, declaration):
    (tmp_path / "jobs.js").write_text(
        declaration + '\nconst {Queue, Worker} = require("bullmq");\n'
        'new Queue("orders"); new Worker("orders");'
    )
    result = extract_event_messaging(tmp_path)
    assert result["producers"] == result["consumers"] == result["links"] == []


@pytest.mark.parametrize("body", [
    'function f(NAME) { new Queue(NAME); }',
    'function f() { let NAME; new Queue(NAME); }',
    'function f({NAME}) { new Queue(NAME); }',
])
def test_bullmq_shadowed_constant_is_not_a_literal_destination(tmp_path, body):
    (tmp_path / "jobs.ts").write_text(
        'import { Queue } from "bullmq";\nconst NAME = "orders";\n' + body
    )
    result = extract_event_messaging(tmp_path)
    assert result["brokers"] == ["bullmq"]
    assert result["producers"] == result["consumers"] == result["links"] == []
    assert result["coverage"]["unresolved_site_count"] == 1


def test_bullmq_local_literal_constant_and_comments_in_parentheses(tmp_path):
    (tmp_path / "jobs.ts").write_text('''import { Queue, Worker } from "bullmq";
function start() {
    const NAME = "orders";
    new Queue((/* name */ NAME));
    new Worker((/* name */ "orders"), async () => {});
}
''')
    result = extract_event_messaging(tmp_path)
    assert [(p["operation"], p["destination"]) for p in result["producers"]] == [("Queue", "orders")]
    assert [(c["operation"], c["destination"]) for c in result["consumers"]] == [("Worker", "orders")]
    assert len(result["links"]) == 1


def test_bullmq_keeps_other_brokers_ambiguous_without_losing_its_constructors(tmp_path):
    (tmp_path / "jobs.ts").write_text('''import { Queue, Worker } from "bullmq";
import Redis from "ioredis";
import { connect } from "nats";
new Queue("orders");
new Worker("orders", async () => {});
client.publish("orders", data);
client.subscribe("orders");
''')
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["destination"]) for p in result["producers"]] == [("bullmq", "orders")]
    assert [(c["broker"], c["destination"]) for c in result["consumers"]] == [("bullmq", "orders")]
    assert len(result["links"]) == 1
    assert result["coverage"]["files_skipped"] == [{
        "path": "jobs.ts", "reason": "multiple broker libraries; destination calls are ambiguous",
    }]


def test_bullmq_import_provenance_does_not_leak_between_files(tmp_path):
    (tmp_path / "producer.js").write_text('import {Queue} from "bullmq"; new Queue("orders");')
    (tmp_path / "unrelated.ts").write_text('''// bullmq
class Worker {}
new Worker("orders");
''')
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["destination"]) for p in result["producers"]] == [("bullmq", "orders")]
    assert result["consumers"] == result["links"] == []


@pytest.mark.parametrize("declaration", [
    'let NAME; NAME = "orders";',
    'let NAME = "orders"; NAME = "orders";',
    'let NAME = "orders"; NAME = "orders"; NAME = "orders";',
    'function init() { let NAME = "orders"; NAME = "orders"; new Queue(NAME); }',
])
def test_bullmq_preserves_unambiguous_string_assignment_resolution(tmp_path, declaration):
    code = 'import { Queue } from "bullmq";\n' + declaration
    if not declaration.startswith("function"):
        code += '\nnew Queue(NAME);'
    (tmp_path / "jobs.ts").write_text(code)
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"]] == [("bullmq", "Queue", "orders")]
    assert result["consumers"] == result["links"] == []


def test_bullmq_missing_constructor_argument_lists_are_unresolved(tmp_path):
    (tmp_path / "jobs.js").write_text('import {Queue, Worker} from "bullmq"; new Queue; new Worker;')
    result = extract_event_messaging(tmp_path)
    assert result["brokers"] == ["bullmq"]
    assert result["producers"] == result["consumers"] == result["links"] == []
    assert {(site["broker"], site["operation"], site["reason"]) for site in result["coverage"]["unresolved_sites"]} == {
        ("bullmq", "Queue", "destination is dynamic or unsupported"),
        ("bullmq", "Worker", "destination is dynamic or unsupported"),
    }


@pytest.mark.parametrize("suffix", ["js", "ts"])
@pytest.mark.parametrize("in_function", [False, True])
def test_bullmq_review_switch_lexical_binding_stays_inside_switch(tmp_path, suffix, in_function):
    body = '''switch (kind) {
    case "local":
        class Queue {}
        new Queue("wrong-local");
        break;
    case "other":
        new Queue("wrong-other");
        break;
}
new Queue("orders");
'''
    if in_function:
        body = 'function start(kind) {\n' + body + '}\n'
    (tmp_path / f"jobs.{suffix}").write_text('import { Queue } from "bullmq";\n' + body)
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"], p["symbol"]) for p in result["producers"]] == [
        ("bullmq", "Queue", "orders", "start" if in_function else None),
    ]
    assert result["consumers"] == result["links"] == []


def test_bullmq_review_switch_discriminant_uses_the_outer_binding(tmp_path):
    (tmp_path / "jobs.ts").write_text('''import { Queue } from "bullmq";
function start() {
    switch (new Queue("orders")) {
        case value:
            const Queue = OtherQueue;
            new Queue("wrong");
    }
}
''')
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"]] == [("bullmq", "Queue", "orders")]
    assert result["consumers"] == result["links"] == []


@pytest.mark.parametrize("suffix", ["js", "ts"])
@pytest.mark.parametrize("operation,remaining_role,remaining_operation", [
    ("Queue", "consumers", "Worker"), ("Worker", "producers", "Queue"),
])
def test_bullmq_review_block_reassignment_invalidates_the_outer_constructor(tmp_path, suffix, operation, remaining_role, remaining_operation):
    (tmp_path / f"jobs.{suffix}").write_text(
        'let { Queue, Worker } = require("bullmq");\n'
        f'{{ {operation} = OtherConstructor; }}\n'
        'new Queue("orders");\nnew Worker("orders", async () => {});'
    )
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result[remaining_role]] == [
        ("bullmq", remaining_operation, "orders"),
    ]
    assert result["producers" if remaining_role == "consumers" else "consumers"] == []
    assert result["links"] == []


@pytest.mark.parametrize("suffix", ["js", "ts"])
def test_bullmq_review_block_reassignment_invalidates_a_namespace(tmp_path, suffix):
    (tmp_path / f"jobs.{suffix}").write_text('''let jobs = require("bullmq");
{ jobs = OtherLibrary; }
new jobs.Queue("orders");
new jobs.Worker("orders", async () => {});
''')
    result = extract_event_messaging(tmp_path)
    assert result["brokers"] == ["bullmq"]
    assert result["producers"] == result["consumers"] == result["links"] == []


@pytest.mark.parametrize("suffix", ["js", "ts"])
def test_bullmq_review_reassigning_a_shadow_does_not_invalidate_the_import(tmp_path, suffix):
    (tmp_path / f"jobs.{suffix}").write_text('''import { Queue } from "bullmq";
function unrelated(Queue) {
    { Queue = OtherQueue; }
    new Queue("wrong");
}
new Queue("orders");
''')
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"]] == [("bullmq", "Queue", "orders")]
    assert result["consumers"] == result["links"] == []


@pytest.mark.parametrize("suffix", ["js", "ts"])
@pytest.mark.parametrize("imported_name", ["NAME", "QUEUE_NAME as NAME"])
def test_bullmq_review_imported_destination_does_not_use_an_unrelated_local_literal(tmp_path, suffix, imported_name):
    (tmp_path / f"jobs.{suffix}").write_text(
        'import { Queue, Worker } from "bullmq";\n'
        f'import {{ {imported_name} }} from "./config";\n'
        'function unrelated() { const NAME = "orders"; }\n'
        'new Queue(NAME);\nnew Worker(NAME, async () => {});\n'
        'new Queue("control");\nnew Worker("control", async () => {});'
    )
    result = extract_event_messaging(tmp_path)
    for role, operation in [("producers", "Queue"), ("consumers", "Worker")]:
        assert [(p["broker"], p["operation"], p["destination"]) for p in result[role]] == [("bullmq", operation, "control")]
    assert [link["destination"] for link in result["links"]] == ["control"]
    assert result["links"][0]["producers"] == result["producers"]
    assert result["links"][0]["consumers"] == result["consumers"]
    assert {(site["broker"], site["operation"]) for site in result["coverage"]["unresolved_sites"]} == {
        ("bullmq", "Queue"), ("bullmq", "Worker"),
    }
    assert result["coverage"]["unresolved_site_count"] == 2


@pytest.mark.parametrize("verified_import", [False, True])
def test_bullmq_review_only_matching_constructors_are_processed(tmp_path, monkeypatch, verified_import):
    import aletheore.event_messaging as messaging

    parts, resolutions = [], []
    original_parts, original_binding = messaging._call_parts, messaging._bullmq_binding

    def call_parts(node, source):
        if node.type == "new_expression":
            parts.append(node.text.decode())
        return original_parts(node, source)

    def binding(node, *args, **kwargs):
        if node.type == "new_expression":
            resolutions.append(node.text.decode())
        return original_binding(node, *args, **kwargs)

    monkeypatch.setattr(messaging, "_call_parts", call_parts)
    monkeypatch.setattr(messaging, "_bullmq_binding", binding)
    code = 'import Redis from "ioredis";\n// bullmq is not import provenance\n'
    code += 'new Date("unrelated");\nnew Other.Queue("unrelated");\nclient.publish("updates", "data");\n'
    if verified_import:
        code += 'import { Queue, Worker } from "bullmq";\nnew Queue("orders");\nnew Worker("orders");\n'
    (tmp_path / "jobs.ts").write_text(code)
    result = extract_event_messaging(tmp_path)
    expected = ['new Queue("orders")', 'new Worker("orders")'] if verified_import else []
    assert sorted(parts) == sorted(resolutions) == expected
    assert [(p["broker"], p["destination"]) for p in result["producers"] if p["broker"] == "redis"] == [("redis", "updates")]
    if verified_import:
        assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"] if p["broker"] == "bullmq"] == [("bullmq", "Queue", "orders")]
        assert [(c["broker"], c["operation"], c["destination"]) for c in result["consumers"]] == [("bullmq", "Worker", "orders")]
        assert [link["destination"] for link in result["links"]] == ["orders"]
    else:
        assert result["consumers"] == result["links"] == []


@pytest.mark.parametrize("suffix", ["js", "ts"])
@pytest.mark.parametrize("write", [
    'for (Queue of [class Other {}]) {}',
    'for (Queue in constructors) {}',
    'for ([Queue] of constructors) {}',
    'Queue++;', '++Queue;', '--Queue;',
    'var Queue = class {};',
])
def test_bullmq_review_constructor_writes_preserve_the_other_import(tmp_path, suffix, write):
    (tmp_path / f"jobs.{suffix}").write_text(
        'var { Queue, Worker } = require("bullmq");\n' + write + '\n'
        'new Queue("orders");\nnew Worker("orders", () => {});'
    )
    result = extract_event_messaging(tmp_path)
    assert result["producers"] == result["links"] == []
    assert [(c["broker"], c["operation"], c["destination"]) for c in result["consumers"]] == [("bullmq", "Worker", "orders")]
    assert result["coverage"]["unresolved_sites"] == []


@pytest.mark.parametrize("kind", ["let", "const", "var"])
def test_bullmq_review_loop_declarations_keep_their_lexical_owner(tmp_path, kind):
    (tmp_path / "jobs.js").write_text(
        'const { Queue, Worker } = require("bullmq");\n'
        f'function start() {{ for ({kind} Queue of constructors) {{ new Queue("wrong"); }}\n'
        'new Queue("after-loop"); }\nnew Queue("orders");\nnew Worker("orders", () => {});'
    )
    result = extract_event_messaging(tmp_path)
    expected = ["orders"] if kind == "var" else ["after-loop", "orders"]
    assert [p["destination"] for p in result["producers"]] == expected
    assert [link["destination"] for link in result["links"]] == ["orders"]
    assert result["links"][0]["consumers"] == result["consumers"]


@pytest.mark.parametrize("suffix", ["js", "ts"])
@pytest.mark.parametrize("write", ['NAME++;', '++NAME;', 'NAME--;', 'for (NAME of names) {}'])
def test_bullmq_review_destination_writes_are_unresolved(tmp_path, suffix, write):
    (tmp_path / f"jobs.{suffix}").write_text(
        'import { Queue, Worker } from "bullmq";\nlet NAME = "orders";\n' + write + '\n'
        'new Queue(NAME);\nnew Worker("orders", () => {});'
    )
    result = extract_event_messaging(tmp_path)
    assert result["producers"] == result["links"] == []
    assert [(c["broker"], c["operation"], c["destination"]) for c in result["consumers"]] == [("bullmq", "Worker", "orders")]
    assert result["coverage"]["unresolved_sites"] == [{
        "broker": "bullmq", "file": f"jobs.{suffix}", "line": 4,
        "operation": "Queue", "reason": "destination is dynamic or unsupported",
    }]


@pytest.mark.parametrize("imports", ['const jobs = require("bullmq");', 'import * as jobs from "bullmq";'])
@pytest.mark.parametrize("write", [
    'jobs.Queue = class {};', 'jobs["Queue"] = class {};',
    'jobs.Queue++;', 'for (jobs["Queue"] of constructors) {}',
    '({Queue: jobs.Queue} = other);',
])
def test_bullmq_review_direct_namespace_member_writes(tmp_path, imports, write):
    (tmp_path / "jobs.js").write_text(
        imports + '\n' + write + '\nnew jobs.Queue("orders");\n'
        'new jobs["Queue"]("orders");\nnew jobs.Worker("orders", () => {});'
    )
    result = extract_event_messaging(tmp_path)
    assert result["producers"] == result["links"] == []
    assert [(c["broker"], c["operation"], c["destination"]) for c in result["consumers"]] == [("bullmq", "Worker", "orders")]
    assert result["coverage"]["unresolved_sites"] == []


def test_bullmq_review_namespace_write_to_a_shadow_stays_local(tmp_path):
    (tmp_path / "jobs.js").write_text('''const jobs = require("bullmq");
function unrelated(jobs) { jobs["Queue"] = class {}; new jobs.Queue("wrong"); }
new jobs.Queue("orders");
new jobs.Worker("orders", () => {});
''')
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"]] == [("bullmq", "Queue", "orders")]
    assert [link["destination"] for link in result["links"]] == ["orders"]


@pytest.mark.parametrize("suffix", ["js", "ts"])
@pytest.mark.parametrize("imports,queue,worker", [
    ('const { Queue, Worker } = require("bullmq");', "Queue", "Worker"),
    ('const { Queue: Q, Worker: W } = require("bullmq");', "Q", "W"),
    ('const jobs = require("bullmq");', "jobs.Queue", "jobs.Worker"),
])
def test_bullmq_review_nested_commonjs_provenance_is_lexical(tmp_path, suffix, imports, queue, worker):
    (tmp_path / f"jobs.{suffix}").write_text(
        f'function start() {{\n{imports}\nnew {queue}("orders");\nnew {worker}("orders", () => {{}});\n}}\n'
        f'new {queue}("wrong");\nnew {worker}("wrong");\n'
        f'function unrelated(require) {{ {imports} new {queue}("wrong"); }}'
    )
    result = extract_event_messaging(tmp_path)
    for role, operation in [("producers", "Queue"), ("consumers", "Worker")]:
        assert [(r["broker"], r["operation"], r["destination"], r["symbol"]) for r in result[role]] == [("bullmq", operation, "orders", "start")]
    assert [link["destination"] for link in result["links"]] == ["orders"]
    assert result["links"][0]["producers"] == result["producers"]
    assert result["links"][0]["consumers"] == result["consumers"]
    assert result["coverage"]["unresolved_sites"] == []


def test_bullmq_review_export_wrapped_commonjs_declaration(tmp_path):
    (tmp_path / "jobs.ts").write_text('''export const { Queue, Worker } = require("bullmq");
new Queue("orders");
new Worker("orders", () => {});
''')
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["destination"]) for p in result["producers"]] == [("bullmq", "orders")]
    assert [(c["broker"], c["destination"]) for c in result["consumers"]] == [("bullmq", "orders")]
    assert [link["destination"] for link in result["links"]] == ["orders"]


def test_bullmq_review_destinations_use_the_nearest_binding(tmp_path):
    (tmp_path / "jobs.ts").write_text('''import { Queue, Worker } from "bullmq";
let NAME;
function first() { const NAME = "orders"; new Queue(NAME); }
function second() { let NAME; NAME = "payments"; new Queue(NAME); }
new Queue(NAME);
new Queue(MISSING);
new Worker("orders", () => {});
new Worker("payments", () => {});
''')
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"], p["symbol"]) for p in result["producers"]] == [
        ("bullmq", "Queue", "orders", "first"), ("bullmq", "Queue", "payments", "second"),
    ]
    assert [link["destination"] for link in result["links"]] == ["orders", "payments"]
    for link in result["links"]:
        assert link["producers"] == [p for p in result["producers"] if p["destination"] == link["destination"]]
        assert link["consumers"] == [c for c in result["consumers"] if c["destination"] == link["destination"]]
    assert {(s["operation"], s["line"]) for s in result["coverage"]["unresolved_sites"]} == {("Queue", 5), ("Queue", 6)}


@pytest.mark.parametrize("destination", ['" orders "', 'NAME', '"   "'])
def test_bullmq_review_whitespace_is_part_of_destination_identity(tmp_path, destination):
    (tmp_path / "jobs.js").write_text(
        'import { Queue, Worker } from "bullmq";\nconst NAME = " orders ";\n'
        f'new Queue({destination});\nnew Worker("orders", () => {{}});'
    )
    result = extract_event_messaging(tmp_path)
    expected = "   " if destination == '"   "' else " orders "
    assert [(p["broker"], p["destination"]) for p in result["producers"]] == [("bullmq", expected)]
    assert [(c["broker"], c["destination"]) for c in result["consumers"]] == [("bullmq", "orders")]
    assert result["links"] == result["coverage"]["unresolved_sites"] == []


@pytest.mark.parametrize("suffix", ["js", "ts"])
@pytest.mark.parametrize("imports,queue,worker", [
    ('import { Queue, Worker } from "bullmq";', '(/* ctor */ (Queue))', '(Worker)'),
    ('import * as jobs from "bullmq";', 'jobs["Queue"]', '(jobs["Worker"])'),
    ('const jobs = require("bullmq");', '(jobs.Queue)', 'jobs["Worker"]'),
])
def test_bullmq_review_constructor_forms_keep_verified_provenance(tmp_path, suffix, imports, queue, worker):
    (tmp_path / f"jobs.{suffix}").write_text(
        imports + f'\nnew {queue}("orders");\nnew {worker}("orders", () => {{}});\n'
        'new (Date)("wrong");\nnew other["Queue"]("wrong");\nnew jobs[property]("wrong");'
    )
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"]] == [("bullmq", "Queue", "orders")]
    assert [(c["broker"], c["operation"], c["destination"]) for c in result["consumers"]] == [("bullmq", "Worker", "orders")]
    assert [link["destination"] for link in result["links"]] == ["orders"]
    assert result["coverage"]["unresolved_sites"] == []


@pytest.mark.parametrize("redeclare", ['var Queue;', 'var {Queue} = require("bullmq");'])
def test_bullmq_review_redeclaration_without_replacing_the_constructor(tmp_path, redeclare):
    (tmp_path / "jobs.js").write_text(
        'var {Queue, Worker} = require("bullmq");\n' + redeclare + '\n'
        'new Queue("orders");\nnew Worker("orders", () => {});'
    )
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"]] == [("bullmq", "Queue", "orders")]
    assert [(c["broker"], c["operation"], c["destination"]) for c in result["consumers"]] == [("bullmq", "Worker", "orders")]
    assert [link["destination"] for link in result["links"]] == ["orders"]


@pytest.mark.parametrize("declaration", ['const [NAME] = "orders";', 'let NAME; [NAME] = "orders";'])
def test_bullmq_review_destructuring_is_not_a_literal_destination_assignment(tmp_path, declaration):
    (tmp_path / "jobs.js").write_text(
        'import {Queue, Worker} from "bullmq";\n' + declaration + '\n'
        'new Queue(NAME);\nnew Worker("orders", () => {});'
    )
    result = extract_event_messaging(tmp_path)
    assert result["producers"] == result["links"] == []
    assert [(c["broker"], c["destination"]) for c in result["consumers"]] == [("bullmq", "orders")]
    assert [(s["broker"], s["operation"]) for s in result["coverage"]["unresolved_sites"]] == [("bullmq", "Queue")]


def test_bullmq_review_same_named_commonjs_imports_keep_their_own_provenance(tmp_path):
    (tmp_path / "jobs.js").write_text('''function first() {
    const {Queue: Job} = require("bullmq"); new Job("orders");
}
function second() {
    const {Worker: Job} = require("bullmq"); new Job("orders", () => {});
}
function unrelated() {
    const {Queue: Job} = require("other"); new Job("wrong");
}
''')
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"], p["symbol"]) for p in result["producers"]] == [("bullmq", "Queue", "orders", "first")]
    assert [(c["broker"], c["operation"], c["destination"], c["symbol"]) for c in result["consumers"]] == [("bullmq", "Worker", "orders", "second")]
    assert [link["destination"] for link in result["links"]] == ["orders"]
    assert result["coverage"]["unresolved_sites"] == []


@pytest.mark.parametrize("suffix", ["js", "ts"])
def test_bullmq_targeted_parenthesized_namespace_receiver(tmp_path, suffix):
    (tmp_path / f"jobs.{suffix}").write_text('''import * as jobs from "bullmq";
new (/* receiver */ (jobs)).Queue("orders");
new jobs.Worker("orders", () => {});
new (other).Queue("wrong");
function unrelated(jobs) { new (jobs).Queue("wrong"); }
''')
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"]] == [("bullmq", "Queue", "orders")]
    assert [(c["broker"], c["operation"], c["destination"]) for c in result["consumers"]] == [("bullmq", "Worker", "orders")]
    assert [link["destination"] for link in result["links"]] == ["orders"]
    assert result["links"][0]["producers"] == result["producers"]
    assert result["links"][0]["consumers"] == result["consumers"]
    assert result["coverage"]["unresolved_sites"] == []


@pytest.mark.parametrize("suffix", ["js", "ts"])
def test_bullmq_targeted_deep_binding_pattern_does_not_crash(tmp_path, suffix):
    from tree_sitter import Parser

    from aletheore.event_messaging import _LANGUAGES

    pattern = "[" * 1100 + "Queue" + "]" * 1100
    code = ('import { Queue, Worker } from "bullmq";\n'
            f'function unrelated(values) {{ const {pattern} = values; new Queue("wrong"); }}\n'
            'new Queue("orders");\nnew Worker("orders", () => {});')
    assert not Parser(_LANGUAGES[f".{suffix}"][1]).parse(code.encode()).root_node.has_error
    (tmp_path / f"jobs.{suffix}").write_text(code)
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"]] == [("bullmq", "Queue", "orders")]
    assert [(c["broker"], c["operation"], c["destination"]) for c in result["consumers"]] == [("bullmq", "Worker", "orders")]
    assert [link["destination"] for link in result["links"]] == ["orders"]
    assert result["coverage"]["unresolved_sites"] == []


@pytest.mark.parametrize("suffix", ["js", "ts"])
@pytest.mark.parametrize("quote", ['"', "'"])
def test_bullmq_targeted_quoted_commonjs_destructuring_keys(tmp_path, suffix, quote):
    (tmp_path / f"jobs.{suffix}").write_text(
        f'const {{{quote}Queue{quote}: Q, {quote}Worker{quote}: W}} = require("bullmq");\n'
        'new Q("orders");\nnew W("orders", () => {});'
    )
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"]] == [("bullmq", "Queue", "orders")]
    assert [(c["broker"], c["operation"], c["destination"]) for c in result["consumers"]] == [("bullmq", "Worker", "orders")]
    assert [link["destination"] for link in result["links"]] == ["orders"]
    assert result["links"][0]["producers"] == result["producers"]
    assert result["links"][0]["consumers"] == result["consumers"]


def test_bullmq_targeted_literal_resolution_work_grows_linearly(tmp_path, monkeypatch):
    import aletheore.event_messaging as messaging

    original_literal = messaging._literal
    work = 0

    def counted_literal(node, source):
        nonlocal work
        value = original_literal(node, source)
        if value == " orders ":
            work += 1
        return value

    monkeypatch.setattr(messaging, "_literal", counted_literal)
    counts = []
    for size in (20, 40):
        (tmp_path / "jobs.js").write_text(
            'import { Queue } from "bullmq";\nlet NAME;\n'
            + 'NAME = " orders ";\n' * size + 'new Queue(NAME);\n' * size
        )
        work = 0
        result = extract_event_messaging(tmp_path)
        counts.append(work)
        assert len(result["producers"]) == size
        assert {(p["broker"], p["operation"], p["destination"]) for p in result["producers"]} == {("bullmq", "Queue", " orders ")}
        assert result["consumers"] == result["links"] == result["coverage"]["unresolved_sites"] == []
    assert counts[1] <= 2 * counts[0] + 2
    assert counts[1] <= 3 * 40


def test_bullmq_targeted_literal_cache_preserves_scopes_and_unresolved_values(tmp_path):
    (tmp_path / "jobs.js").write_text('''import { Queue, Worker } from "bullmq";
function first() {
    let NAME; NAME = " orders "; NAME = " orders ";
    new Queue(NAME);
    new Worker(NAME, () => {});
}
function second() {
    const NAME = "payments";
    new Queue(NAME);
    new Worker(NAME, () => {});
}
function ambiguous() {
    let NAME = "orders"; NAME = "payments";
    new Queue(NAME);
    new Worker(NAME, () => {});
}
function dynamic() {
    const NAME = `orders-${suffix}`;
    new Queue(NAME);
    new Worker(NAME, () => {});
}
function parameter(NAME) {
    new Queue(NAME);
    new Worker(NAME, () => {});
}
''')
    result = extract_event_messaging(tmp_path)
    for role, operation in [("producers", "Queue"), ("consumers", "Worker")]:
        assert [(r["broker"], r["operation"], r["destination"], r["symbol"]) for r in result[role]] == [
            ("bullmq", operation, " orders ", "first"), ("bullmq", operation, "payments", "second"),
        ]
    assert [link["destination"] for link in result["links"]] == [" orders ", "payments"]
    assert result["coverage"]["unresolved_site_count"] == 6
    assert {(s["operation"], s["line"]) for s in result["coverage"]["unresolved_sites"]} == {
        ("Queue", 14), ("Worker", 15), ("Queue", 19), ("Worker", 20), ("Queue", 23), ("Worker", 24),
    }


@pytest.mark.parametrize("suffix", ["js", "ts"])
def test_bullmq_remaining_parameter_default_uses_outer_destination(tmp_path, suffix):
    (tmp_path / f"jobs.{suffix}").write_text('''import { Queue, Worker } from "bullmq";
const NAME = "orders";
function start(q = new Queue(NAME)) { var NAME = "payments"; }
function shadowed(NAME, q = new Queue(NAME)) {}
new Worker("orders", () => {});
new Worker("payments", () => {});
''')
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"], p["line"]) for p in result["producers"]] == [("bullmq", "Queue", "orders", 3)]
    assert [(c["broker"], c["destination"]) for c in result["consumers"]] == [("bullmq", "orders"), ("bullmq", "payments")]
    assert [link["destination"] for link in result["links"]] == ["orders"]
    assert result["links"][0]["producers"] == result["producers"]
    assert [c["destination"] for c in result["links"][0]["consumers"]] == ["orders"]
    assert [(s["operation"], s["line"]) for s in result["coverage"]["unresolved_sites"]] == [("Queue", 4)]


@pytest.mark.parametrize("suffix", ["js", "ts"])
@pytest.mark.parametrize("imports,constructor,shadow,worker", [
    ('import { Queue, Worker } from "bullmq";', "Queue", "Queue", "Worker"),
    ('import * as jobs from "bullmq";', "jobs.Queue", "jobs", "jobs.Worker"),
])
def test_bullmq_remaining_parameter_default_uses_outer_constructor(tmp_path, suffix, imports, constructor, shadow, worker):
    (tmp_path / f"jobs.{suffix}").write_text(
        imports + '\n'
        f'function start(q = new {constructor}("orders")) {{ var {shadow} = Other; new {constructor}("wrong-body"); }}\n'
        f'function shadowed({shadow}, q = new {constructor}("wrong-parameter")) {{}}\n'
        f'new {worker}("orders", () => {{}});'
    )
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"]] == [("bullmq", "Queue", "orders")]
    assert [(c["broker"], c["operation"], c["destination"]) for c in result["consumers"]] == [("bullmq", "Worker", "orders")]
    assert [link["destination"] for link in result["links"]] == ["orders"]
    assert result["coverage"]["unresolved_sites"] == []


@pytest.mark.parametrize("suffix", ["js", "ts"])
@pytest.mark.parametrize("catch,body,linked", [
    ("Queue", 'var Queue = class {}; new Queue("wrong");', True),
    ("error", 'var Queue = class {};', False),
    ("Queue", 'var Queue; new Queue("wrong");', True),
])
def test_bullmq_remaining_catch_var_initializer_targets_the_catch_binding(tmp_path, suffix, catch, body, linked):
    (tmp_path / f"jobs.{suffix}").write_text(
        'var { Queue, Worker } = require("bullmq");\n'
        f'try {{}} catch ({catch}) {{ {body} }}\n'
        'new Queue("orders");\nnew Worker("orders", () => {});'
    )
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"]] == ([("bullmq", "Queue", "orders")] if linked else [])
    assert [(c["broker"], c["operation"], c["destination"]) for c in result["consumers"]] == [("bullmq", "Worker", "orders")]
    assert [link["destination"] for link in result["links"]] == (["orders"] if linked else [])
    assert result["coverage"]["unresolved_sites"] == []


@pytest.mark.parametrize("declaration,verified", [
    ('import jobs = require("bullmq");', True),
    ('import jobs = require("other"); // bullmq', False),
    ('import type jobs = require("bullmq");', False),
])
def test_bullmq_remaining_typescript_import_equals(tmp_path, declaration, verified):
    (tmp_path / "jobs.ts").write_text(
        declaration + '\nnew jobs.Queue("orders");\nnew jobs.Worker("orders", () => {});\n'
        'function unrelated(jobs: Other) { new jobs.Queue("wrong"); }'
    )
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"]] == ([("bullmq", "Queue", "orders")] if verified else [])
    assert [(c["broker"], c["operation"], c["destination"]) for c in result["consumers"]] == ([("bullmq", "Worker", "orders")] if verified else [])
    assert [link["destination"] for link in result["links"]] == (["orders"] if verified else [])
    assert result["coverage"]["unresolved_sites"] == []


@pytest.mark.parametrize("suffix", ["js", "ts"])
@pytest.mark.parametrize("replacement", ['', 'Q = class {};'])
def test_bullmq_remaining_commonjs_property_import_keeps_initializer_identity(tmp_path, suffix, replacement):
    (tmp_path / f"jobs.{suffix}").write_text(
        'let Q = require("bullmq").Queue;\nconst W = require("bullmq").Worker;\n'
        '{ const Q = Other; new Q("wrong"); }\n' + replacement + '\n'
        'new Q("orders");\nnew W("orders", () => {});'
    )
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"]] == ([] if replacement else [("bullmq", "Queue", "orders")])
    assert [(c["broker"], c["operation"], c["destination"]) for c in result["consumers"]] == [("bullmq", "Worker", "orders")]
    assert [link["destination"] for link in result["links"]] == ([] if replacement else ["orders"])
    assert result["coverage"]["unresolved_sites"] == []


@pytest.mark.parametrize("imports", [
    'function require(name) { return {}; } const Q = require("bullmq").Queue; const W = require("bullmq").Worker;',
    'const Q = require("other").Queue; const W = require("other").Worker; // bullmq',
    'const Q = require("bullmq").QueueEvents; const W = require("bullmq").Other;',
    'const Q = require("bullmq")[property]; const W = require("bullmq")[property];',
    'const Q = require("bullmq").nested.Queue; const W = require("bullmq").nested.Worker;',
])
def test_bullmq_remaining_commonjs_property_import_requires_verified_direct_require(tmp_path, imports):
    (tmp_path / "jobs.js").write_text(imports + '\nnew Q("orders");\nnew W("orders", () => {});')
    result = extract_event_messaging(tmp_path)
    assert result["producers"] == result["consumers"] == result["links"] == []
    assert result["coverage"]["unresolved_sites"] == []


@pytest.mark.parametrize("suffix", ["js", "ts"])
def test_bullmq_parameter_var_redeclaration_preserves_unknown_origin(tmp_path, suffix):
    (tmp_path / f"jobs.{suffix}").write_text('''function start(Queue) {
    new Queue("orders");
    var { Queue } = require("bullmq");
}
class OtherQueue {}
start(OtherQueue);
const { Queue, Worker } = require("bullmq");
new Queue("control");
new Worker("control", () => {});
new Worker("orders", () => {});
''')
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"]] == [("bullmq", "Queue", "control")]
    assert [(c["broker"], c["operation"], c["destination"]) for c in result["consumers"]] == [
        ("bullmq", "Worker", "control"), ("bullmq", "Worker", "orders"),
    ]
    assert [link["destination"] for link in result["links"]] == ["control"]
    assert result["links"][0]["producers"] == result["producers"]
    assert [c["destination"] for c in result["links"][0]["consumers"]] == ["control"]
    assert result["coverage"]["unresolved_sites"] == []


@pytest.mark.parametrize("suffix,wrapper", [("js", "({})"), ("ts", "{} as any"), ("ts", "{}!")])
@pytest.mark.parametrize("imports,queue,worker", [
    ('const jobs = {module};', "jobs.Queue", "jobs.Worker"),
    ('var {{Queue, Worker}} = {module};', "Queue", "Worker"),
    ('const Q = {queue}; const W = {worker};', "Q", "W"),
    ('const Q = ({module}).Queue; const W = ({module}).Worker;', "Q", "W"),
])
def test_bullmq_wrapped_commonjs_imports(tmp_path, suffix, wrapper, imports, queue, worker):
    module = 'require("bullmq")'
    imports = imports.format(module=wrapper.format(module), queue=wrapper.format(module + '.Queue'),
                             worker=wrapper.format(module + '.Worker'))
    (tmp_path / f"jobs.{suffix}").write_text(
        imports + f'\nnew {queue}("orders");\nnew {worker}("orders", () => {{}});'
    )
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"]] == [("bullmq", "Queue", "orders")]
    assert [(c["broker"], c["operation"], c["destination"]) for c in result["consumers"]] == [("bullmq", "Worker", "orders")]
    assert [link["destination"] for link in result["links"]] == ["orders"]
    assert result["links"][0]["producers"] == result["producers"]
    assert result["links"][0]["consumers"] == result["consumers"]
    assert result["coverage"]["unresolved_sites"] == []


@pytest.mark.parametrize("prefix,package", [('const require = load;', "bullmq"), ('', "other")])
def test_bullmq_wrapped_commonjs_imports_preserve_require_verification(tmp_path, prefix, package):
    module = f'require("{package}")'
    (tmp_path / "jobs.ts").write_text(
        prefix + '\n// bullmq\n'
        f'const jobs = ({module} as any)!;\n'
        f'const {{Queue, Worker}} = ({module})!;\n'
        f'const Q = ({module}.Queue as any)!; const W = ({module}.Worker)!;\n'
        'new jobs.Queue("orders"); new jobs.Worker("orders");\n'
        'new Queue("orders"); new Worker("orders");\nnew Q("orders"); new W("orders");'
    )
    result = extract_event_messaging(tmp_path)
    assert result["producers"] == result["consumers"] == result["links"] == []
    assert result["coverage"]["unresolved_sites"] == []


@pytest.mark.parametrize("suffix", ["js", "ts"])
@pytest.mark.parametrize("body", [
    'if (true) { function Queue() {} }',
    'switch (1) { case 1: function Queue() {} }',
    '{ { function Queue() {} } }',
    'try { throw 0; } catch (Queue) { { function Queue() {} } }',
])
def test_bullmq_sloppy_block_function_replaces_var_import(tmp_path, suffix, body):
    (tmp_path / f"jobs.{suffix}").write_text(
        'var { Queue } = require("bullmq");\n' + body + '\nnew Queue("wrong");'
    )
    result = extract_event_messaging(tmp_path)
    assert result["producers"] == result["consumers"] == result["links"] == []
    assert result["coverage"]["unresolved_sites"] == []


@pytest.mark.parametrize("suffix", ["js", "ts"])
def test_bullmq_sloppy_block_function_in_function_shadows_locally(tmp_path, suffix):
    (tmp_path / f"jobs.{suffix}").write_text(
        'var { Queue } = require("bullmq");\n'
        'function f() { if (true) { function Queue() {} } new Queue("wrong"); }\n'
        'new Queue("orders");'
    )
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"]] == [("bullmq", "Queue", "orders")]
    assert result["consumers"] == result["links"] == []
    assert result["coverage"]["unresolved_sites"] == []


@pytest.mark.parametrize("suffix", ["js", "ts"])
@pytest.mark.parametrize("code", [
    '"use strict";\nvar { Queue } = require("bullmq");\nif (true) { function Queue() {} }\nnew Queue("orders");',
    'import { Queue } from "bullmq";\nif (true) { function Queue() {} }\nnew Queue("orders");',
    'let { Queue } = require("bullmq");\nif (true) { function Queue() {} }\nnew Queue("orders");',
    'var { Queue } = require("bullmq");\nif (true) { async function Queue() {} }\nnew Queue("orders");',
    'var { Queue } = require("bullmq");\nif (true) { function* Queue() {} }\nnew Queue("orders");',
    'var { Queue } = require("bullmq");\n{ let Queue = Other; { function Queue() {} } }\nnew Queue("orders");',
    'var { Queue } = require("bullmq");\nfunction g() { "use strict"; if (true) { function Queue() {} } new Queue("orders"); }',
    'var { Queue } = require("bullmq");\nlog(import.meta.url);\nif (true) { function Queue() {} }\nnew Queue("orders");',
])
def test_bullmq_block_function_does_not_replace_import_when_strict_blocked_or_non_plain(tmp_path, suffix, code):
    (tmp_path / f"jobs.{suffix}").write_text(code)
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"]] == [("bullmq", "Queue", "orders")]
    assert result["consumers"] == result["links"] == []
    assert result["coverage"]["unresolved_sites"] == []


@pytest.mark.parametrize("suffix", ["mjs", "mts"])
def test_bullmq_module_extension_block_function_does_not_replace_import(tmp_path, suffix):
    (tmp_path / f"jobs.{suffix}").write_text(
        'var { Queue } = require("bullmq"); if (true) { function Queue() {} } new Queue("orders");'
    )
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"]] == [("bullmq", "Queue", "orders")]
    assert result["consumers"] == result["links"] == []
    assert result["coverage"]["unresolved_sites"] == []


@pytest.mark.parametrize("code", [
    'var { Queue } = require("bullmq"); namespace N { function Queue() {} } new Queue("orders");',
    'var { Queue } = require("bullmq"); module N { function Queue() {} } new Queue("orders");',
    'var { Queue } = require("bullmq"); abstract class A { m() { if (1) { function Queue() {} } new Queue("orders"); } }',
    'var { Queue } = require("bullmq"); { abstract class Queue {} { function Queue() {} } } new Queue("orders");',
])
def test_bullmq_block_function_does_not_replace_import_in_ts_namespace_or_abstract_class(tmp_path, code):
    (tmp_path / "jobs.ts").write_text(code)
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"]] == [("bullmq", "Queue", "orders")]
    assert result["consumers"] == result["links"] == []
    assert result["coverage"]["unresolved_sites"] == []


@pytest.mark.parametrize("write", [
    '(jobs as any).Queue = X;',
    '(jobs satisfies any).Queue = X;',
    '(<any>jobs).Queue = X;',
    'jobs!.Queue = X;',
    '(jobs as any)["Queue"] = X;',
    'jobs[("Queue" as const)] = X;',
])
def test_bullmq_typescript_wrapped_namespace_writes(tmp_path, write):
    (tmp_path / "jobs.ts").write_text(
        'const jobs = require("bullmq");\n' + write + '\n'
        'new jobs.Queue("wrong");\nnew jobs.Worker("orders", async () => {});'
    )
    result = extract_event_messaging(tmp_path)
    assert result["producers"] == result["links"] == []
    assert [(c["broker"], c["operation"], c["destination"]) for c in result["consumers"]] == [("bullmq", "Worker", "orders")]
    assert result["coverage"]["unresolved_sites"] == []


@pytest.mark.parametrize("producer", [
    'new Queue("orders" as const);',
    'new Queue(("orders"));',
    'new Queue("orders" satisfies string);',
    'new Queue(<const>"orders");',
    'const NAME = ("orders"); new Queue(NAME);',
    'const NAME = "orders" as const; new Queue((NAME));',
])
def test_bullmq_typescript_wrapped_destinations_resolve(tmp_path, producer):
    (tmp_path / "jobs.ts").write_text(
        'import { Queue, Worker } from "bullmq";\n' + producer + '\n'
        'new Worker("orders", async () => {});'
    )
    result = extract_event_messaging(tmp_path)
    assert [(p["broker"], p["operation"], p["destination"]) for p in result["producers"]] == [("bullmq", "Queue", "orders")]
    assert [(c["broker"], c["operation"], c["destination"]) for c in result["consumers"]] == [("bullmq", "Worker", "orders")]
    assert [link["destination"] for link in result["links"]] == ["orders"]
    assert result["coverage"]["unresolved_sites"] == []


def test_bullmq_typescript_wrapped_template_substitution_stays_unresolved(tmp_path):
    (tmp_path / "jobs.ts").write_text(
        'import { Queue } from "bullmq";\nnew Queue(`${x}` as string);'
    )
    result = extract_event_messaging(tmp_path)
    assert result["producers"] == result["consumers"] == result["links"] == []
    assert result["coverage"]["unresolved_site_count"] == 1


def test_a_rabbit_listener_mentioned_in_a_comment_does_not_hide_kafka_calls(tmp_path):
    prod, _ = scan(tmp_path, "send.py", '''from kafka import KafkaProducer
# unlike a Java @RabbitListener, this publishes
producer = KafkaProducer()
producer.send("orders", b"x")
''')
    assert prod == [("orders", "send")]


def test_kotlin_raw_string_destinations_are_names(tmp_path):
    _, cons = scan(tmp_path, "Listeners.kt", '''class Listeners {
  @RabbitListener(queues = ["""orders""", "fixed"])
  fun onMessage(body: String) {}

  @JmsListener(destination = """$dynamic""")
  fun onJms(body: String) {}
}
''')
    assert sorted(cons) == [("fixed", "RabbitListener"), ("orders", "RabbitListener")]


def test_kotlin_templates_with_non_ascii_names_are_not_destinations(tmp_path):
    _, cons = scan(tmp_path, "Listeners.kt", '''class Listeners {
  @RabbitListener(queues = ["$é"])
  fun onMessage(body: String) {}
}
''')
    assert cons == []


def test_comment_like_text_inside_a_kotlin_raw_string_is_kept(tmp_path):
    _, cons = scan(tmp_path, "Listeners.kt", '''class Listeners {
  @JmsListener(destination = """orders"/*archive*/""" /* a real comment */)
  fun onMessage(body: String) {}

  @RabbitListener(queues = ["""a"//b""", "c"])
  fun onOther(body: String) {}
}
''')
    assert sorted(cons) == [('a"//b', "RabbitListener"), ("c", "RabbitListener"), ('orders"/*archive*/', "JmsListener")]


def test_kafka_subscribe_topic_kwarg_ignores_unrelated_string_args(tmp_path):
    _, cons = scan(tmp_path, "consumer.py", '''
from kafka import KafkaConsumer
consumer = KafkaConsumer()
consumer.subscribe(topics=["orders"], group_id="billing-worker", client_id="svc")
''')
    assert ("orders", "subscribe") in cons
    assert all(name not in {"billing-worker", "svc"} for name, _ in cons)
