from __future__ import annotations

import io

import pytest

from aletheore import safe_xml


_INTERNAL_ENTITY = b'''<!DOCTYPE project [<!ENTITY payload "expanded">]>
<project><name>&payload;</name></project>'''


def test_safe_xml_accepts_normal_namespaced_maven_documents():
    root = safe_xml.fromstring(
        '<project xmlns="http://maven.apache.org/POM/4.0.0">'
        "<dependencies><dependency><artifactId>example</artifactId>"
        "</dependency></dependencies></project>"
    )

    assert root.find("{http://maven.apache.org/POM/4.0.0}dependencies") is not None


def test_safe_xml_rejects_internal_dtd_and_entity_expansion():
    with pytest.raises(safe_xml.ParseError):
        safe_xml.fromstring(_INTERNAL_ENTITY)


def test_safe_xml_fromstring_rejects_oversized_remote_documents():
    with pytest.raises(safe_xml.ParseError, match="byte limit"):
        safe_xml.fromstring(b" " * (safe_xml.MAX_XML_BYTES + 1))


def test_safe_xml_rejects_external_entities_without_opening_the_target(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("must not be read", encoding="utf-8")
    xml = (
        f'<!DOCTYPE project [<!ENTITY payload SYSTEM "{secret.as_uri()}">]>'
        "<project>&payload;</project>"
    )

    with pytest.raises(safe_xml.ParseError):
        safe_xml.fromstring(xml)


def test_safe_xml_parse_uses_the_same_dtd_policy(tmp_path):
    manifest = tmp_path / "AndroidManifest.xml"
    manifest.write_bytes(_INTERNAL_ENTITY)

    with pytest.raises(safe_xml.ParseError):
        safe_xml.parse(manifest)


def test_safe_xml_parse_rejects_oversized_documents(tmp_path):
    manifest = tmp_path / "oversized.xml"
    manifest.write_bytes(b" " * (safe_xml.MAX_XML_BYTES + 1))

    with pytest.raises(safe_xml.ParseError, match="byte limit"):
        safe_xml.parse(manifest)


def test_repository_xml_readers_skip_documents_with_dtds(tmp_path):
    from aletheore.dead_code import _android_manifest_entry_points
    from aletheore.static_analysis.dependency_lockfile_scanner import _has_nuget_dependencies
    from aletheore.vulnerabilities import _parse_maven_pins, _parse_nuget_pins

    dtd_pom = tmp_path / "pom.xml"
    dtd_pom.write_bytes(
        b'''<!DOCTYPE project [<!ENTITY payload "expanded">]>
        <project><dependencies><dependency><groupId>org.example</groupId>
        <artifactId>unsafe</artifactId><version>1.0</version></dependency>
        </dependencies></project>'''
    )
    assert _parse_maven_pins(tmp_path) == []

    csproj = tmp_path / "Example.csproj"
    csproj.write_bytes(
        b'''<!DOCTYPE Project [<!ENTITY payload "expanded">]>
        <Project><ItemGroup><PackageReference Include="Unsafe" Version="1.0" />
        </ItemGroup></Project>'''
    )
    assert not _has_nuget_dependencies(csproj)
    assert _parse_nuget_pins(tmp_path) == []

    (tmp_path / "AndroidManifest.xml").write_bytes(
        b'''<!DOCTYPE manifest [<!ENTITY payload "expanded">]>
        <manifest><application><activity android:name="example.Main" />
        </application></manifest>'''
    )
    assert _android_manifest_entry_points(tmp_path) == set()


def test_remote_maven_pom_dtd_is_treated_as_unknown_license(monkeypatch):
    # A response that cannot be parsed is a failed lookup: reported unknown, and not cached.
    from aletheore import licenses

    monkeypatch.setattr(
        licenses.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: io.BytesIO(_INTERNAL_ENTITY),
    )

    with pytest.raises(licenses._LicenseLookupFailed):
        licenses._fetch_one_license(("org.example:unsafe", "1.0", "Maven"), 1)


def test_remote_oversized_maven_pom_is_treated_as_unknown_license(monkeypatch):
    from aletheore import licenses

    monkeypatch.setattr(
        licenses.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: io.BytesIO(b" " * (safe_xml.MAX_XML_BYTES + 1)),
    )

    with pytest.raises(licenses._LicenseLookupFailed):
        licenses._fetch_one_license(("org.example:unsafe", "1.0", "Maven"), 1)
