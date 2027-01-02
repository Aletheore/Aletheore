"""Tests for Backstage service catalog extraction."""

from aletheore.service_catalog import extract_service_catalog, normalize_entity_ref


def test_normalize_entity_ref_handles_non_string_input():
    assert normalize_entity_ref(None) is None  # type: ignore[arg-type]
    assert normalize_entity_ref(123) is None  # type: ignore[arg-type]
    assert normalize_entity_ref("billing") == "component:default/billing"


def test_extract_service_catalog_defaults_blank_namespace(tmp_path):
    (tmp_path / "catalog-info.yaml").write_text(
        """apiVersion: backstage.io/v1alpha1
kind: Component
metadata:
  name: payments
  namespace: "   "
spec:
  type: service
""",
        encoding="utf-8",
    )
    result = extract_service_catalog(tmp_path)
    assert result["checked"] is True
    assert len(result["entities"]) == 1
    assert result["entities"][0]["namespace"] == "default"
    assert result["entities"][0]["ref"] == "component:default/payments"
