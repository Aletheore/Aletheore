from pathlib import Path

(Path.home() / ".claude" / "settings.json").write_text("{}")  # ruleid: python-global-home-write
global_target = Path.home() / ".codex" / "hooks"  # ruleid: python-global-home-write
global_target.mkdir(exist_ok=True)
Path("~/.config/tool/settings.json").expanduser().write_text("{}")  # ruleid: python-global-home-write
Path("repo/.claude/settings.json").write_text("{}")
Path.home().joinpath(".claude").read_text()
