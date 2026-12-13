"""Import both real panels with host stubs. No GTK display or Moonraker required."""
import ast
import importlib.util
import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace
from unittest.mock import Mock
from xml.etree import ElementTree

import pytest


ROOT = Path(__file__).resolve().parents[1] / "KlipperScreen"


@pytest.fixture(params=["acepro", "acepro_redesign"])
def panel_module(request, monkeypatch):
    monkeypatch.delenv("ACEPRO_BASE_PANEL", raising=False)
    monkeypatch.setitem(sys.modules, "gi", Mock())
    monkeypatch.setitem(sys.modules, "gi.repository", Mock())
    monkeypatch.setitem(sys.modules, "ks_includes.screen_panel", SimpleNamespace(ScreenPanel=object))
    monkeypatch.setitem(sys.modules, "ks_includes.widgets.keypad", SimpleNamespace(Keypad=object))
    spec = importlib.util.spec_from_file_location(request.param, ROOT / (request.param + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("language,chinese", [("en", False), ("zh-CN", True), ("zh_CN.UTF-8", True),
                                               ("zh_Hans", True), ("de", False)])
def test_language_and_fallback(panel_module, language, chinese):
    base = getattr(panel_module, "base", panel_module)
    screen = SimpleNamespace(_config=SimpleNamespace(get_main_config=lambda: {"language": language}))
    panel = panel_module.Panel.__new__(panel_module.Panel)
    panel._ace_messages = base._load_messages(screen)
    assert panel._tr("Load") == ("进料" if chinese else "Load")
    assert panel._tr("Load Tool T{0}", 5) == ("T5 进料" if chinese else "Load Tool T5")
    assert panel._tr("Missing {0}", "{料卷}") == "Missing {料卷}"
    panel._ace_messages["Missing {0}"] = "bad {1}"
    assert panel._tr("Missing {0}", "原文") == "Missing 原文"


def test_panel_help_and_payloads(panel_module):
    base = getattr(panel_module, "base", panel_module)
    panel = panel_module.Panel.__new__(panel_module.Panel)
    panel._ace_messages = base._load_messages(SimpleNamespace(lang="zh_CN"))
    panel._screen = Mock()
    panel._send_gcode = Mock()
    panel._force_unload(3)
    panel._send_gcode.assert_called_once_with("ACE_SMART_UNLOAD TOOL=3")
    assert "强制退料" in panel._screen.show_popup_message.call_args[0][0]


@pytest.mark.parametrize("language,expected", [("zh_CN", "进料"), ("en", "Load")])
def test_host_gettext_and_window_orientation(panel_module, language, expected):
    base = getattr(panel_module, "base", panel_module)
    config = SimpleNamespace(lang=SimpleNamespace(info=lambda: {"language": language}),
                             get_main_config=lambda: {"language": "system_lang"})
    panel = panel_module.Panel.__new__(panel_module.Panel)
    panel._screen = SimpleNamespace(_config=config, width=480, height=800, vertical_mode=True)
    panel._ace_messages = base._load_messages(panel._screen)
    assert panel._tr("Load") == expected
    assert panel._is_portrait()
    panel._screen.width, panel._screen.height, panel._screen.vertical_mode = 480, 320, False
    assert not panel._is_portrait()


def test_catalog_markup_and_translation_references():
    catalog = json.loads((ROOT / "acepro_zh_cn.json").read_text(encoding="utf-8"))
    for key, value in catalog.items():
        assert value.strip()
        assert sorted(re.findall(r"{\d+}|%s", key)) == sorted(re.findall(r"{\d+}|%s", value)), key
        if key.startswith("<"):
            ElementTree.fromstring(value)
    for path in ROOT.glob("acepro*.py"):
        for call in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "_tr":
                if isinstance(call.args[0], ast.Constant):
                    assert call.args[0].value in catalog, (path, call.lineno)
