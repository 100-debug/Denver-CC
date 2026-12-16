"""Check that the project roles can be parsed and are reachable from the dispatch guide."""
from pathlib import Path
import tomllib

ROOT = Path(__file__).resolve().parents[1]
ROLES = {"product", "rider_experience", "data_integrity", "privacy", "quality", "release"}


def check(root):
    guide = (root / "AGENTS.md").read_text(encoding="utf-8")
    directory = root / ".codex" / "agents"
    names = set()
    for path in sorted(directory.glob("*.toml")):
        with path.open("rb") as stream:
            spec = tomllib.load(stream)
        for key in ("name", "description", "developer_instructions"):
            if not isinstance(spec.get(key), str) or not spec[key].strip():
                raise ValueError(f"{path.name} needs a nonempty {key}")
        name = spec["name"]
        if name != path.stem or name in names:
            raise ValueError(f"{path.name} needs a matching, unique name")
        if f"| `{name}` |" not in guide:
            raise ValueError(f"{name} is missing from the dispatch table")
        names.add(name)
    if missing := ROLES - names:
        raise ValueError(f"Missing required roles {sorted(missing)}")
    return sorted(names)


if __name__ == "__main__":
    print("Validated project agents", ", ".join(check(ROOT)))
