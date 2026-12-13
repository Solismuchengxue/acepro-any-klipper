"""Offline checks for the bilingual manual, command examples and assets."""
import os
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
# Walk documentation folders only. Never scan a contributor's local tmp/ or venv.
DOCS = [p for folder in ("", "docs", "docs/milestones", "fluidd", "orca_plugin",
                          "KlipperScreen", "profiles/saf", "variants/cfs-chute")
        for p in (ROOT / folder).glob("*.md") if p.name != "DEVLOG.md"]


def read(path):
    return path.read_text(encoding="utf-8")


def prose(path):
    return re.sub(r"^\s*```.*?^\s*```\s*$", "", read(path), flags=re.M | re.S)


def anchors(path):
    content = prose(path)
    result = set(re.findall(r'<a\s+(?:id|name)="([^"]+)"', content))
    for heading in re.findall(r"^#{1,6}\s+(.+)", content, flags=re.M):
        heading = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", heading)
        result.add(re.sub(r"[^\w -]", "", heading.lower()).replace(" ", "-"))
    return result


def test_document_targets_and_fragments():
    errors = []
    for doc in DOCS:
        body = prose(doc)
        refs = re.findall(r"\]\(([^)\s]+)", body) + re.findall(r'(?:href|src)="([^"]+)"', body)
        for ref in refs:
            url = urlsplit(ref)
            if url.scheme or url.netloc:
                continue
            target = (doc.parent / unquote(url.path)).resolve() if url.path else doc
            if not target.is_relative_to(ROOT) or not target.exists() or (
                url.fragment and target.suffix == ".md" and unquote(url.fragment) not in anchors(target)
            ):
                errors.append(f"{doc.relative_to(ROOT)} -> {ref}")
    assert not errors, "\n".join(errors)


def test_bilingual_navigation():
    for name in ("README.md", "docs/README.en.md"):
        sections = re.findall(r"^## (\d+)\. ", prose(ROOT / name), flags=re.M)
        assert list(map(int, sections)) == list(range(1, 18)), name
    for doc in DOCS:
        if doc.name.endswith(".zh-CN.md") or doc.name in {
            "AGENTS.md", "TODO.md", "README.en.md", "LOCALIZATION.md",
            "PRD.md", "BLUEPRINT.md", "ROADMAP.md", "M1_PLAN.md"
        }:
            continue
        other = ROOT / "docs/README.en.md" if doc == ROOT / "README.md" else doc.with_suffix(".zh-CN.md")
        for source, target in ((doc, other), (other, doc)):
            ref = Path(os.path.relpath(target, source.parent)).as_posix()
            assert f"]({ref})" in read(source), source
        assert re.search(r"[\u4e00-\u9fff]", read(other))


def test_command_examples_preserve_machine_input():
    def lines(name):
        return [line.split("#")[0].rstrip() for line in read(ROOT / name).splitlines()
                if line.split("#")[0].strip()]
    assert lines("docs/example_cmds.txt") == lines("docs/example_cmds.zh-CN.txt")


def test_bilingual_figures():
    manual = "\n".join(map(read, DOCS))
    for original in (ROOT / "docs/img").glob("*.svg"):
        if original.name.endswith(".zh-CN.svg"):
            continue
        translated = original.with_suffix(".zh-CN.svg")
        assert translated.name in manual
        base = ET.parse(original).getroot()
        localized = ET.parse(translated).getroot()
        assert localized.get("viewBox") == base.get("viewBox")
        assert [e.tag for e in base.iter()] == [e.tag for e in localized.iter()]
        assert re.search(r"[\u4e00-\u9fff]", "".join(localized.itertext()))
    for original in (ROOT / "docs/img").glob("fluidd-*.png"):
        if not original.name.endswith("-zh-CN.png"):
            translated = original.with_name(original.stem + "-zh-CN.png")
            assert translated.name in manual
            assert translated.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


def test_panel_screenshots_and_install_notes():
    for filename, doc in (
        ("docs/img/klipperscreen-default.zh-CN.png", "KlipperScreen/REDESIGN.zh-CN.md"),
        ("docs/img/klipperscreen-redesign.zh-CN.png", "KlipperScreen/REDESIGN.zh-CN.md"),
        ("docs/img/klipperscreen-dryer.zh-CN.png", "KlipperScreen/REDESIGN.zh-CN.md"),
        ("orca_plugin/spool-toolhead-mapper.zh-CN.png", "orca_plugin/INSTALL.zh-CN.md"),
    ):
        path = ROOT / filename
        assert path.name in read(ROOT / doc)
        assert path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    for name in ("orca_plugin/INSTALL.md", "orca_plugin/INSTALL.zh-CN.md", "docs/README.en.md"):
        current = prose(ROOT / name).split("**Legacy instructions below.**")[0]
        for label in ("Install plugin", "Activate", "Spools and Toolheads",
                      "Spool and Toolhead Map", "spool_toolhead_mapper.py"):
            assert label in current, (name, label)
        assert "File → Plugins" not in current
