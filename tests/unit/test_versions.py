"""Toutes les versions affichées ou livrées doivent être identiques (issue #85)."""

import importlib.metadata
import json
import re
import tomllib
from pathlib import Path

from typer.testing import CliRunner

from anonyfiles_cli.commands import utils

ROOT = Path(__file__).resolve().parents[2]
GUI = ROOT / "anonyfiles_gui"


def _toml(path: Path) -> dict:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


VERSION = _toml(ROOT / "pyproject.toml")["project"]["version"]


def test_all_manifests_share_the_same_version():
    lock = _json(GUI / "package-lock.json")
    cargo_lock = _toml(GUI / "src-tauri" / "Cargo.lock")

    versions = {
        "package.json": _json(GUI / "package.json")["version"],
        "package-lock.json": lock["version"],
        "package-lock.json (racine)": lock["packages"][""]["version"],
        "Cargo.toml": _toml(GUI / "src-tauri" / "Cargo.toml")["package"]["version"],
        "Cargo.lock": next(
            p["version"] for p in cargo_lock["package"] if p["name"] == "anonyfiles_gui"
        ),
    }

    assert versions == dict.fromkeys(versions, VERSION)


def test_tauri_reads_its_version_from_package_json():
    config = _json(GUI / "src-tauri" / "tauri.conf.json")
    assert config["version"] == "../package.json"


def test_changelog_latest_entry_matches_version():
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    latest = re.search(r"^## \[(\d+\.\d+\.\d+)\]", changelog, re.MULTILINE)
    assert latest is not None
    assert latest.group(1) == VERSION


def test_about_view_has_no_hardcoded_version():
    about = GUI / "src" / "lib" / "components" / "AboutView.svelte"
    assert not re.search(r"v\d+\.\d+\.\d+", about.read_text(encoding="utf-8"))


def test_cli_version_command_uses_package_metadata(monkeypatch):
    monkeypatch.setattr(importlib.metadata, "version", lambda _name: "9.8.7")
    result = CliRunner().invoke(utils.app, ["version"])
    assert result.exit_code == 0
    assert "Version 9.8.7" in result.output


def test_cli_version_command_survives_missing_metadata(monkeypatch):
    def missing(name):
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "version", missing)
    result = CliRunner().invoke(utils.app, ["version"])
    assert result.exit_code == 0
    assert "Version inconnue" in result.output
