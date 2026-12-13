"""Offline checks for Fluidd's two patches and the bundled production build."""

import ast
from collections import Counter
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import zipfile

import pytest


FLUIDD = Path(__file__).resolve().parents[1] / "fluidd"
BASE = FLUIDD / "fluidd-acepro.patch"
I18N = FLUIDD / "fluidd-acepro-i18n.patch"
BUNDLE = FLUIDD / "fluidd-v1.37.7-acepro.zip"


@pytest.fixture(scope="module")
def panels(tmp_path_factory):
    # All ACE panel sources are new files in the base patch. Reconstruct
    # those files offline, without requiring the full Fluidd checkout.
    root = tmp_path_factory.mktemp("fluidd")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CEILING_DIRECTORIES"] = str(root.parent)

    def apply(*args):
        subprocess.run(
            ["git", "-c", "core.autocrlf=false", "apply", *args],
            check=True, cwd=root, env=env, capture_output=True,
        )
        return {p.name: p.read_text(encoding="utf-8")
                for p in (root / "src").rglob("*") if p.is_file()}

    before = apply("--include=src/components/widgets/acepro/*",
                   "--include=src/views/Ace.vue", str(BASE))
    assert "AceProCard.vue" in before and "Ace.vue" in before
    after = apply(str(I18N))
    assert set(after) == set(before) | {"aceText.ts"}
    return before, after


def test_fluidd_translations_and_parameters(panels):
    _, after = panels
    helper = after["aceText.ts"]
    entries = helper.split(" = {\n", 1)[1].split("\n}", 1)[0]
    messages = ast.literal_eval("{" + entries + "}")
    assert len(messages) == len(entries.splitlines())
    assert "i18n.locale === 'zh-CN'" in helper
    assert "translated || source" in helper
    for source, translated in messages.items():
        assert translated.strip(), source
        assert sorted(re.findall(r"\{\d+\}", source)) == sorted(
            re.findall(r"\{\d+\}", translated)
        ), source

    code = "\n".join(after.values())
    literals = set(re.findall(r"aceText\('([^']+)'", code))
    dynamic = {"Cards", "Compact strip", "Spool rack", "Table", "Nylon (PA)",
               "initializing", "connecting", "connected", "reconnecting",
               "disabled", "exact", "material", "next", "ready", "empty"}
    assert not (literals | dynamic) - messages.keys()
    assert code.count("this.$confirm(") == code.count("...this.aceConfirmButtons")
    assert messages["Yes"] == "确认" and messages["No"] == "取消"


def test_fluidd_commands_and_mapping_unchanged(panels):
    before, after = panels
    for name, original in before.items():
        # The translation layer must preserve commands, argument keys,
        # state transitions and calls that start printing.
        commands = r"\b(?:[A-Z]+_[A-Z_]+|[A-Z_]+=|SocketActions\.\w+)\b"
        assert Counter(re.findall(commands, original)) == Counter(
            re.findall(commands, after[name])
        ), name
        for line in original.splitlines():
            if "this.aceSendGcode(" in line or "this.mapping =" in line:
                assert line in after[name]
    assert before["aceUi.ts"] == after["aceUi.ts"]
    assert before["printStartState.ts"] == after["printStartState.ts"]


def test_fluidd_zip_and_checksum():
    digest = hashlib.sha256(BUNDLE.read_bytes()).hexdigest()
    assert BUNDLE.with_suffix(".zip.sha256").read_text(encoding="ascii").strip() == (
        f"{digest}  {BUNDLE.name}"
    )
    with zipfile.ZipFile(BUNDLE) as bundle:
        assert bundle.testzip() is None
        files = bundle.namelist()
        assert len(files) == len(set(files))
        assert {"index.html", "config.json", "sw.js"} <= set(files)
        for name in files:
            path = PurePosixPath(name)
            assert not path.is_absolute() and ".." not in path.parts
            assert "\\" not in name and ":" not in name and not name.endswith(".map")
        assert json.loads(bundle.read("release_info.json"))["version"] == "v1.37.7"
        js = b"".join(bundle.read(name) for name in files if name.endswith(".js"))
        for label in ("ACE Pro 料卷", "状态与统计", "选择 ACE 料卷",
                      "ACE Pro spools", "Health and counters", "ACE_SET_TOOL_MAP"):
            assert label.encode("utf-8") in js
