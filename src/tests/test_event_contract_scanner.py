from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
from aletheore.static_analysis.event_contract_scanner import check_event_contracts


_EVENT_USES = [
    ("python", ".py", 'bus.publish("orders.created", payload)\nbus.subscribe("orders.created", handler)\n'),
    ("javascript", ".js", 'bus.publish("orders.created", payload); bus.subscribe("orders.created", handler);\n'),
    ("typescript", ".ts", 'bus.emit("orders.created", payload); bus.on("orders.created", handler);\n'),
    ("go", ".go", 'package p\nfunc f(){ bus.Publish("orders.created", payload); bus.Subscribe("orders.created", handler) }\n'),
    ("rust", ".rs", 'fn f(){ bus.publish("orders.created", payload); bus.subscribe("orders.created", handler); }\n'),
    ("java", ".java", 'class E { void f(){ bus.publish("orders.created", payload); bus.subscribe("orders.created", handler); } }\n'),
    ("kotlin", ".kt", 'fun f(){ bus.publish("orders.created", payload); bus.subscribe("orders.created", handler) }\n'),
    ("ruby", ".rb", 'bus.publish("orders.created", payload)\nbus.subscribe("orders.created", handler)\n'),
    ("php", ".php", '<?php $bus->publish("orders.created", $payload); $bus->subscribe("orders.created", $handler);\n'),
    ("c", ".c", 'void f(){ publish("orders.created", payload); subscribe("orders.created", handler); }\n'),
    ("cpp", ".cpp", 'void f(){ publish("orders.created", payload); subscribe("orders.created", handler); }\n'),
    ("csharp", ".cs", 'class E { void F(){ bus.Publish("orders.created", payload); bus.Subscribe("orders.created", handler); } }\n'),
    ("swift", ".swift", 'func f(){ bus.publish("orders.created", payload); bus.subscribe("orders.created", handler) }\n'),
]


def test_matches_literal_producers_and_consumers_for_every_supported_language(tmp_path):
    supported = {language for language, _grammar in LANGUAGE_BY_EXTENSION.values()}
    assert {language for language, _extension, _source in _EVENT_USES} == supported
    for language, extension, source in _EVENT_USES:
        (tmp_path / f"module{extension}").write_text(source)

    assert check_event_contracts(tmp_path)["findings"] == []


def test_reports_producers_and_consumers_without_counterparts(tmp_path):
    (tmp_path / "events.py").write_text(
        'bus.publish("orphan.out", payload)\n'
        'bus.subscribe("orphan.in", handler)\n'
        'bus.publish("matched", payload)\n'
        'bus.consume("matched", handler)\n'
    )

    findings = check_event_contracts(tmp_path)["findings"]

    assert {finding["rule_id"] for finding in findings} == {
        "event-producer-without-consumer",
        "event-consumer-without-producer",
    }
    assert {finding["message"] for finding in findings} == {
        "Event 'orphan.out' is produced locally but no literal consumer was found.",
        "Event 'orphan.in' is consumed locally but no literal producer was found.",
    }


def test_dynamic_event_names_are_not_guessed(tmp_path):
    (tmp_path / "events.py").write_text("bus.publish(event_name, payload)\nbus.subscribe(topic, handler)\n")

    assert check_event_contracts(tmp_path)["findings"] == []


def test_scans_nested_project_directories(tmp_path):
    nested = tmp_path / "src" / "events"
    nested.mkdir(parents=True)
    (nested / "producer.py").write_text('bus.publish("lost.event", payload)\n')

    result = check_event_contracts(tmp_path)

    assert result["findings"][0]["path"] == "src/events/producer.py"


def test_event_contract_scan_reads_source_beyond_previous_file_cap(tmp_path):
    source = tmp_path / "events.py"
    source.write_text(
        "# " + ("large event source padding " * 20_000) + "\n"
        + 'bus.publish("late.event", payload)\n',
        encoding="utf-8",
    )
    assert source.stat().st_size > 256_000

    result = check_event_contracts(tmp_path)

    assert [finding["rule_id"] for finding in result["findings"]] == [
        "event-producer-without-consumer"
    ]
    assert result["tools_skipped"] == []
