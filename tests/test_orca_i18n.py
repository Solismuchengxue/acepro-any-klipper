"""Exercise the real panel template and slicing step without a printer."""
import importlib.util
import json
from pathlib import Path
import re
from types import SimpleNamespace
import sys

import pytest


@pytest.fixture
def plugin(monkeypatch, tmp_path):
    api = SimpleNamespace(ScriptPluginCapabilityBase=object, SlicingPipelineCapabilityBase=object,
                          Step=SimpleNamespace(psGCodePostProcess=1))
    host = SimpleNamespace(ui=SimpleNamespace(create_dock_panel=lambda **kw: SimpleNamespace(**kw)))
    orca = SimpleNamespace(script=api, slicing=api, host=host, base=object, plugin=lambda cls: cls,
                           ExecutionResult=SimpleNamespace(success=lambda message="": message))
    monkeypatch.setitem(sys.modules, "orca", orca)
    path = Path(__file__).resolve().parents[1] / "orca_plugin" / "spool_toolhead_mapper.py"
    spec = importlib.util.spec_from_file_location("mapper", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.SAVE_FILE = tmp_path / "choices.json"
    mod.log_line = lambda *_: None
    mod._http_get = lambda *_: pytest.fail("unexpected network")
    return mod


@pytest.mark.parametrize("objects,reason,original", [
    (["ace"], "未找到 ACE 驱动对象", "printer has no ACE driver object"),
    (["filament_switch_sensor filament0"], "未检测到 filament0..3 传感器", "printer has no filament0..3 sensors"),
    ([], "未检测到 ACE Pro", "this printer has neither"),
    (None, "offline & {T0}", "offline & {T0}"),
])
def test_printer_failure_localized_only_for_display(plugin, objects, reason, original):
    def offline_response(url, *_):
        if objects is None:
            raise OSError("offline & {T0}")
        if url.endswith("/printer/objects/list"):
            return json.dumps({"result": {"objects": objects}})
        if url.endswith("tmt1.ini"):
            return ""
        return json.dumps({"result": {"status": {}}})

    plugin._http_get = offline_response
    panel = plugin.SpoolsPanel()
    panel._base = lambda: "https://printer.invalid"
    logs = []
    plugin.log_line = logs.append
    for lang in ("zh-CN", "en"):
        panel.get_config = lambda: json.dumps({"language": lang})
        panel._refresh()
        assert (reason if lang == "zh-CN" else original) in panel.error
        assert original in logs[-1]
    assert logs[0] == logs[1]


def test_panel_locales(plugin, monkeypatch):
    panel = plugin.SpoolsPanel()
    assert panel.get_default_config()["language"] == "zh-CN"
    panel._open()
    assert panel.panel.title == "料卷与工具头"
    assert "自动匹配" in panel.panel.html
    panel._refresh()
    assert "尚未设置地址" in panel.error
    panel.on_close()
    panel.get_config = lambda: '{"language":"en"}'
    panel._open()
    assert "Save address" in panel.panel.html
    assert plugin.panel_html("unsupported") == plugin.panel_html("en")
    tokens = re.findall(r"\[\[(.*?)\]\]", plugin._PANEL_TEMPLATE)
    assert set(tokens) == set(plugin._PANEL_ZH)
    assert all(plugin._PANEL_ZH.values())
    for lang in ("en", "zh-CN"):
        assert "[[" not in plugin.panel_html(lang)
    monkeypatch.delitem(plugin._PANEL_ZH, "Save address")
    assert "Save address" in plugin.panel_html()


@pytest.mark.parametrize("kind", ["ace", "wm", ""])
@pytest.mark.parametrize("enabled", [False, True])
def test_mapping_independent_of_language(plugin, tmp_path, kind, enabled):
    path = tmp_path / "图 & 色.gcode"
    original = "; layer\nT0\nT1\n"
    context = SimpleNamespace(step=1, gcode_path=str(path), output_name=str(path),
                              config_value={"filament_colour": "#112233;#445566",
                                            "filament_type": "PLA;PLA"}.get)
    processed = []
    logs = []
    for lang in ("en", "zh-CN"):
        logs.append([])
        plugin.log_line = logs[-1].append
        path.write_text(original, encoding="utf-8")
        plugin.STATE.update(kind=kind, enabled=enabled, spools=[
            {"tool": i, "colour": color, "ready": True, "material": "PLA"}
            for i, color in enumerate(("#445566", "#112233"))
        ] if kind else [])
        step = plugin.SpoolToolheadMap()
        step.get_config = lambda: json.dumps({"language": lang, "live_lookup": False})
        message = step.execute(context)
        assert bool(re.search("[一-鿿]", message.split(":", 1)[0])) == (lang == "zh-CN")
        result = path.read_text(encoding="utf-8")
        if kind and enabled:
            assert kind.upper() + "_SET_TOOL_MAP MAP=0:1,1:0" in result
            assert 'FILE="图 & 色.gcode" KEEP_EXISTING=1' in result
            assert str(tmp_path) not in result
            step.execute(context)
            assert path.read_text(encoding="utf-8") == result
        else:
            assert result == original
        processed.append(result)
    assert processed[0] == processed[1]
    assert logs[0] == logs[1]


def test_warnings_and_purge(plugin):
    warnings = plugin.warnings_for([{"index": i} for i in range(2)], [{"tool": 0, "ready": False}],
                                   {0: 0, 1: 0}, "wm", zh=True)
    assert "同时分配" in warnings[0][0] and "无料" in warnings[1][1]
    lines = ["T0\n", "T1\n"]
    args = (lines, None, [], 1, plugin.PURGE_DEFAULTS)
    assert plugin.apply_purge(*args, zh=True)[0] == plugin.apply_purge(*args)[0] == lines
    assert "冲刷" in plugin.apply_purge(*args, zh=True)[1]


@pytest.mark.parametrize("step_lang,panel_lang", [("en", "zh-CN"), ("zh-CN", "en")])
def test_separate_panel_and_step_feedback(plugin, tmp_path, step_lang, panel_lang):
    path = tmp_path / "双色.gcode"
    path.write_text("T0\n", encoding="utf-8")
    cfg = {"filament_colour": "#112233", "filament_type": "PLA"}
    ctx = SimpleNamespace(step=1, gcode_path=str(path), output_name=path.name,
                          config_value=cfg.get)
    plugin.STATE.update(kind="ace", spools=[
        {"unit": 0, "tool": 0, "colour": "#112233", "ready": True, "material": "PLA"}
    ], purge=dict(plugin.PURGE_DEFAULTS, enabled=True))
    step = plugin.SpoolToolheadMap()
    calls = []
    step.get_config = lambda: calls.append("read") or json.dumps(
        {"language": step_lang, "live_lookup": False})
    message = step.execute(ctx)
    assert calls == ["read"]
    assert ("按切片结果" in message) == (step_lang == "zh-CN")
    assert ("flush volumes not found" in message) == (step_lang == "en")
    assert path.read_text(encoding="utf-8").startswith("; Spool and Toolhead Mapper (ace): T0 as sliced")
    panel = plugin.SpoolsPanel()
    panel.get_config = lambda: json.dumps({"language": panel_lang})
    sent = []
    panel.panel = SimpleNamespace(post=sent.append)
    panel.error = ""
    panel._push()
    assert ("按切片结果" in sent[0]["last"]) == (panel_lang == "zh-CN")
    assert ("as sliced" in sent[0]["last"]) == (panel_lang == "en")
    assert ("未找到冲刷体积" in sent[0]["purge_last"]) == (panel_lang == "zh-CN")
    assert ("flush volumes not found" in sent[0]["purge_last"]) == (panel_lang == "en")
