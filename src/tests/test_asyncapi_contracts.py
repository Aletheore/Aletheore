from aletheore.asyncapi_contracts import extract_asyncapi_contracts


def test_asyncapi_document_and_local_reference_are_read_past_former_byte_budgets(tmp_path):
    (tmp_path / "asyncapi.yaml").write_text(
        "asyncapi: 2.6.0\n# " + ("x" * (4 * 1024 * 1024))
        + "\nchannels:\n  orders:\n    $ref: ./parts.yaml#/channels/orders\n",
        encoding="utf-8",
    )
    (tmp_path / "parts.yaml").write_text(
        "# " + ("y" * (4 * 1024 * 1024))
        + "\nchannels:\n  orders:\n    publish:\n      operationId: publishOrder\n",
        encoding="utf-8",
    )

    result = extract_asyncapi_contracts(tmp_path)

    assert [item["operation_id"] for item in result["operations"]] == ["publishOrder"]
    assert result["coverage"]["unresolved_references"] == 0


def test_asyncapi_v2_resolves_repository_local_references_across_files(tmp_path):
    (tmp_path / 'asyncapi.yaml').write_text('''asyncapi: 2.6.0
channels:
  orders:
    $ref: ./parts/channels.yaml#/channels/orders
''')
    (tmp_path / 'parts').mkdir()
    (tmp_path / 'parts/channels.yaml').write_text('''channels:
  orders:
    publish:
      $ref: ./operations.yaml#/publishOrder
''')
    (tmp_path / 'parts/operations.yaml').write_text('''publishOrder:
  operationId: publishOrder
  message:
    $ref: ./messages.yaml#/OrderCreated
''')
    (tmp_path / 'parts/messages.yaml').write_text('''OrderCreated:
  name: OrderCreated
''')

    result = extract_asyncapi_contracts(tmp_path)

    assert len(result['operations']) == 1
    assert result['operations'][0]['channel'] == 'orders'
    assert result['operations'][0]['action'] == 'send'
    assert result['operations'][0]['operation_id'] == 'publishOrder'
    assert result['operations'][0]['messages'] == ['OrderCreated']
    assert result['coverage']['local_reference_files_seen'] == 3
    assert result['coverage']['unresolved_references'] == 0
    assert result['coverage']['remote_references_resolved'] is False


def test_asyncapi_v3_resolves_external_operation_channel_and_message(tmp_path):
    (tmp_path / 'asyncapi.json').write_text('''{
      "asyncapi":"3.0.0",
      "channels":{"orders":{"$ref":"./parts/channels.json#/channels/orders"}},
      "operations":{"publishOrder":{"$ref":"./parts/operations.json#/publishOrder"}}
    }''')
    (tmp_path / 'parts').mkdir()
    (tmp_path / 'parts/channels.json').write_text('{"channels":{"orders":{"address":"orders.created"}}}')
    (tmp_path / 'parts/operations.json').write_text('''{"publishOrder":{
      "action":"send", "channel":{"$ref":"./channels.json#/channels/orders"},
      "messages":[{"$ref":"./messages.json#/messages/Order"}]
    }}''')
    (tmp_path / 'parts/messages.json').write_text('{"messages":{"Order":{"name":"OrderCreated"}}}')

    result = extract_asyncapi_contracts(tmp_path)

    assert len(result['operations']) == 1
    assert result['operations'][0]['channel'] == 'orders.created'
    assert result['operations'][0]['messages'] == ['OrderCreated']
    assert result['coverage']['local_reference_files_seen'] == 3


def test_asyncapi_remote_and_repository_escape_references_stay_unresolved(tmp_path):
    (tmp_path / 'asyncapi.yaml').write_text('''asyncapi: 2.6.0
channels:
  remote:
    $ref: https://contracts.example/channels.yaml#/channels/orders
  escape:
    $ref: ../../../outside.yaml#/channels/orders
''')

    result = extract_asyncapi_contracts(tmp_path)

    assert result['operations'] == []
    assert result['coverage']['unresolved_references'] == 2
    assert result['coverage']['remote_references_resolved'] is False


def test_asyncapi_malformed_reference_types_are_reported_without_crashing(tmp_path):
    (tmp_path / 'asyncapi.yaml').write_text('''asyncapi: 2.6.0
channels:
  malformed:
    $ref: []
''')

    result = extract_asyncapi_contracts(tmp_path)

    assert result['operations'] == []
    assert result['coverage']['unresolved_references'] == 1


def test_asyncapi_ref_to_oneof_message_and_external_operation_keeps_root_protocols(tmp_path):
    (tmp_path / 'parts').mkdir()
    (tmp_path / 'asyncapi.yaml').write_text('''asyncapi: 2.6.0
servers:
  production:
    url: broker.example.com
    protocol: kafka
channels:
  orders:
    publish:
      $ref: ./parts/operations.yaml#/publishOrder
''')
    (tmp_path / 'parts' / 'operations.yaml').write_text('''publishOrder:
  operationId: publishOrder
  message:
    $ref: '#/messages/AllOrders'
messages:
  AllOrders:
    oneOf:
      - name: OrderCreated
      - name: OrderCancelled
''')

    result = extract_asyncapi_contracts(tmp_path)

    op = result['operations'][0]
    assert op['messages'] == ['OrderCancelled', 'OrderCreated']
    assert op['protocols'] == ['kafka']
