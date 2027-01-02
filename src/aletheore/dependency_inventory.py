"""Build a local inventory of dependencies found in supported manifests."""

from pathlib import Path

from aletheore.vulnerabilities import collect_pins


def inventory_from_collected_pins(pins: list, manifests_by_pin: dict, info: dict) -> dict:
    """Build stable inventory evidence from the shared manifest parse."""
    components = [
        {
            "ecosystem": ecosystem,
            "name": name,
            "version": version,
            "manifests": sorted(manifests_by_pin.get((name, version, ecosystem), ["."])),
        }
        for name, version, ecosystem in sorted(pins, key=lambda pin: (pin[2], pin[0], pin[1]))
    ]
    result = {
        "checked": True,
        "reason": None,
        "component_count": len(components),
        "components": components,
    }
    if any(directory != "." for directory in info["manifest_dirs"]):
        result["manifest_dirs"] = info["manifest_dirs"]
    if info["manifest_dirs_truncated"]:
        result["note"] = (
            f"{info['manifest_dirs_total']} manifest directories found; only the "
            f"{len(info['manifest_dirs'])} shallowest were checked"
        )
    if info.get("dependency_tree_truncation_reasons"):
        notes = [result["note"]] if result.get("note") else []
        notes.append(
            "Some dependency data was truncated: "
            + "; ".join(info["dependency_tree_truncation_reasons"])
        )
        result["note"] = "; ".join(notes)
    if info["unreadable_manifest_dirs"]:
        result["unreadable_manifest_dirs"] = info["unreadable_manifest_dirs"]
    return result


def check_dependency_inventory(repo_path: Path) -> dict:
    """Return every package pin collected from supported manifests.

    This is deliberately a local-only operation. It does not install packages
    or contact registries; the separate vulnerability and license checks add
    their registry-backed assessments to AIR.
    """
    try:
        pins, manifests_by_pin, info = collect_pins(repo_path)
    except Exception as exc:  # the inventory runs on every scan: a bad manifest must cost it, never the scan
        return {
            "checked": False,
            "reason": f"could not read a dependency manifest: {exc}",
            "component_count": 0,
            "components": [],
        }

    return inventory_from_collected_pins(pins, manifests_by_pin, info)
