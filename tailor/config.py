"""Loads config/settings.toml and .env. Paths in settings are relative to the repo root."""

from __future__ import annotations

import os
import shutil
import tomllib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

from tailor import ROOT
from tailor.validate.lexicon import Lexicon
from tailor.validate.lint import LintRules


@dataclass(frozen=True)
class Settings:
    master_docx: Path
    master_json: Path
    runs_dir: Path
    cache_dir: Path
    provider: str
    base_url: str
    model: str
    temperature: float
    seed: int | None
    timeout_seconds: float
    max_pages: int
    soffice_path: str
    min_bullets_per_role: int
    export_title: str
    config_dir: Path

    @property
    def api_key(self) -> str | None:
        return os.environ.get("OPENROUTER_API_KEY") or None

    def lexicon(self) -> Lexicon:
        return _lexicon(str(self.config_dir / "tech_lexicon.txt"))

    def lint_rules(self) -> LintRules:
        return LintRules.load(self.config_dir / "lint.toml")

    def frameworks(self) -> dict[str, list[str]]:
        data = tomllib.loads((self.config_dir / "frameworks.toml").read_text(encoding="utf-8"))
        return data.get("industries", {})

    def soffice(self) -> str | None:
        return find_soffice(self.soffice_path)


@lru_cache(maxsize=4)
def _lexicon(path: str) -> Lexicon:
    return Lexicon.load(Path(path))


def find_soffice(configured: str = "") -> str | None:
    """Path to LibreOffice's command-line program, or None if it is not installed."""
    if configured:
        return configured if Path(configured).exists() else None
    for name in ("soffice.com", "soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found
    for candidate in (
        r"C:\Program Files\LibreOffice\program\soffice.com",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.com",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
        "/usr/bin/soffice",
    ):
        if Path(candidate).exists():
            return candidate
    return None


def load_settings(root: Path = ROOT, config_dir: Path | None = None) -> Settings:
    load_dotenv(root / ".env")
    config_dir = config_dir or root / "config"
    data = tomllib.loads((config_dir / "settings.toml").read_text(encoding="utf-8"))
    paths, llm, render, export = data["paths"], data["llm"], data["render"], data["export"]
    return Settings(
        master_docx=root / paths["master_docx"],
        master_json=root / paths["master_json"],
        runs_dir=root / paths["runs_dir"],
        cache_dir=root / paths["cache_dir"],
        provider=llm.get("provider", "openrouter"),
        base_url=llm["base_url"],
        model=llm["model"],
        temperature=float(llm.get("temperature", 0)),
        seed=llm.get("seed"),
        timeout_seconds=float(llm.get("timeout_seconds", 90)),
        max_pages=int(render.get("max_pages", 2)),
        soffice_path=render.get("soffice_path", ""),
        min_bullets_per_role=int(render.get("min_bullets_per_role", 2)),
        export_title=export.get("title", "{name} Resume"),
        config_dir=config_dir,
    )
