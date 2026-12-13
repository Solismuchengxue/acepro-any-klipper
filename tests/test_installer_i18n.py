"""Offline checks for the installer, optional templates and standalone tools."""
import json
from pathlib import Path
import re
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
LOCALIZE = ROOT / "tools" / "localize_config.py"
FILES = sorted(path for directory in ("config", "examples", "profiles", "variants")
               for path in (ROOT / directory).rglob("*.cfg"))


def cli(*args):
    return subprocess.run([sys.executable, "-I", "-X", "utf8", *args],
                          capture_output=True, encoding="utf-8", cwd=ROOT)


def test_templates_round_trip(tmp_path):
    zh = tmp_path / "简体中文"
    en = tmp_path / "English"
    result = cli(LOCALIZE, "--output-dir", zh, *FILES)
    assert result.returncode == 0, result.stderr
    result = cli(LOCALIZE, "--lang", "en", "--output-dir", en, *zh.glob("*.cfg"))
    assert result.returncode == 0, result.stderr
    for path in FILES:
        assert path.read_bytes() == (en / path.name).read_bytes(), path
        assert re.search(r"[\u4e00-\u9fff]", (zh / path.name).read_text(encoding="utf8"))
    assert "language: zh-CN" in (zh / "acepro_setting.cfg").read_text(encoding="utf8")
    assert "取消打印|INSERT_CANCEL_PRINT" in (zh / "acepro.cfg").read_text(encoding="utf8")
    # Never overwrite output files in an existing user directory.
    assert cli(LOCALIZE, "--output-dir", zh, *FILES).returncode != 0


def test_all_messages_and_controls():
    catalog = json.loads((ROOT / "tools/config_messages.zh-CN.json").read_text(encoding="utf8"))
    assert len(catalog) == len(set(catalog.values()))
    source = {line.strip() for path in FILES for line in path.read_text(encoding="utf8").splitlines()}
    labels = re.compile(r"action_respond|action_raise|RESPOND |M11[78] |description:|set msg|MSG=")
    controls = {'RESPOND TYPE=command MSG="action:prompt_show"',
                'RESPOND TYPE=command MSG=action:prompt_end', 'RESPOND TYPE=echo MSG="{msg}"'}
    assert {s for s in source if not s.startswith("#") and labels.search(s)} - controls == set(catalog)
    # Verify Jinja arguments, button commands, format specifiers and units.
    pattern = re.compile(r"%[.0-9]*[sdf]|(?:action:prompt_\w+)|(?:\|[A-Z_0-9]+\")|"
                         r'\{[^{}"]*\}|mm/min|mm/s|mm(?![A-Za-z])|°C')
    for original, translated in catalog.items():
        assert re.search(r"[\u4e00-\u9fff]", translated)
        assert pattern.findall(original) == pattern.findall(translated), original
        if original.startswith(("M117 ", "M118 ", "description:")):
            assert original.split()[0] == translated.split()[0]
        else:
            assert re.sub(r'"[^"]*"', '""', original) == re.sub(r'"[^"]*"', '""', translated)
        assert original.count('"') == translated.count('"')


def test_custom_values_and_unknown_messages(tmp_path):
    source = tmp_path / "custom.cfg"
    data = '[ace]\nlanguage: en\nmy_value: 123  # 特殊🌟\nRESPOND MSG="My own message!"\n'
    source.write_bytes(data.encode())
    assert cli(LOCALIZE, "--in-place", source).returncode == 0
    assert source.read_bytes().decode() == data.replace("language: en", "language: zh-CN")


@pytest.mark.parametrize("script,english,chinese", [
    ("tools/ace_console.py", "diagnostic console", "诊断控制台"),
    ("tools/ace_cfg_tool.py", "Small config editor", "配置文件工具"),
    ("tools/validate_config.py", "Check a Klipper", "只读检查"),
    ("tools/fluidd_macros.py", "Fluidd macro category", "宏分类"),
    ("slicer/orca_flush_to_purgelength.py", "Usage:", "用法"),
])
def test_tools_help(script, english, chinese):
    for language, expected in (("en", english), ("zh-CN", chinese)):
        result = cli(script, "--lang", language, "--help")
        assert result.returncode == 0, result.stderr
        assert expected in result.stdout


@pytest.mark.parametrize("script", [
    "tools/ace_console.py", "tools/validate_config.py", "tools/localize_config.py",
])
def test_parser_help_and_errors(script):
    for lang in ("zh-CN", "en"):
        help_text = cli(script, "--lang", lang, "--help")
        assert help_text.returncode == 0
        failed = cli(script, "--lang", lang)
        assert failed.returncode == 2
        if lang == "zh-CN":
            for label in ("用法", "位置参数", "选项", "显示帮助"):
                assert label in help_text.stdout
            assert "show this help message" not in help_text.stdout
            assert "参数错误" in failed.stderr
        else:
            assert "用法" not in help_text.stdout
            assert "参数错误" not in failed.stderr
        assert "--lang" in help_text.stdout and "--lang" in failed.stderr


def test_validator_same_codes_across_languages(tmp_path):
    cfg = tmp_path / "printer.cfg"
    cfg.write_bytes(b"[foo]\npin: virtual_pin:foo\n#*# <---------------------- SAVE_CONFIG ---------------------->\n[wrong]\n")
    for language in ("zh-CN", "en"):
        out = cli("tools/validate_config.py", "--codes", "--lang", language, cfg)
        assert out.returncode == 1
        assert "[ACE_SAVE_CONFIG]" in out.stdout
        assert "[ACE_VIRTUAL_PIN]" in out.stdout


def test_slicer_output_is_language_independent(tmp_path):
    paths = [tmp_path / (language + ".gcode") for language in ("zh-CN", "en")]
    for path in paths:
        path.write_bytes(b"; flush_volumes_matrix = 0,10,20,0\nT0\nT1\n")
        result = cli("slicer/orca_flush_to_purgelength.py", path, "--lang", path.stem)
        assert result.returncode == 0, result.stderr
    assert paths[0].read_bytes() == paths[1].read_bytes()


def test_disconnected_sensor_edits_are_never_activated(tmp_path):
    template = (ROOT / "config/acepro_setting.cfg").read_text(encoding="utf-8")
    old = tmp_path / "old.cfg"
    new = tmp_path / "new.cfg"
    old.write_bytes(template.encode())
    fresh = cli("tools/ace_cfg_tool.py", "temps", old, "1", "-", "legacy")
    assert fresh.returncode == 0, fresh.stderr
    edited = old.read_text(encoding="utf-8").replace(
        "#ace_instance: 1", "#ace_instance: 1\n# keep this disabled")
    old.write_bytes(edited.encode())
    new.write_bytes(template.encode())
    upgrade = cli("tools/ace_cfg_tool.py", "temps", new, "3", old, fresh.stdout.strip())
    assert upgrade.returncode == 0, upgrade.stderr
    text = new.read_text(encoding="utf-8")
    assert "#[temperature_sensor acepro_temp_2]" in text
    assert "\n# keep this disabled\n" in text
    assert "\n[temperature_sensor acepro_temp_3]\n" in text


def test_legacy_custom_sensor_and_invalid_count(tmp_path):
    template = (ROOT / "config/acepro_setting.cfg").read_text(encoding="utf-8")
    old = tmp_path / "old.cfg"
    old.write_bytes(template.replace("#ace_instance: 1", "#ace_instance: 1  # 自定义").encode())
    new = tmp_path / "new.cfg"
    new.write_bytes(template.encode())
    for count in ("0", "unknown"):
        result = cli("tools/ace_cfg_tool.py", "temps", new, count, old, "legacy")
        assert result.returncode != 0
        assert new.read_bytes() == template.encode()
    result = cli("tools/ace_cfg_tool.py", "temps", new, "2", old, "legacy")
    assert result.returncode == 0, result.stderr
    assert new.read_text(encoding="utf-8") == old.read_text(encoding="utf-8")


def test_temperature_options_across_blank_lines(tmp_path):
    template = (ROOT / "config/acepro_setting.cfg").read_text(encoding="utf-8")
    path = tmp_path / "settings.cfg"
    source = tmp_path / "installed.cfg"
    block = ("[temperature_sensor acepro_temp_2]\nsensor_type: temperature_ace\n"
             "ace_instance: 1\n\n# min_temp: -20\nmin_temp: 0\n\nmax_temp: 67\n"
             "\n# calibration\nsmooth_time: 1.5")
    source.write_bytes((block + "\n\n# Next section description\n\n"
                        "[temperature_sensor acepro_temp_20]\nmax_temp: 95\n").encode())
    path.write_bytes(template.encode())
    disable = cli("tools/ace_cfg_tool.py", "temps", path, "1", source, "legacy")
    assert disable.returncode == 0, disable.stderr
    disabled = path.read_text(encoding="utf-8")
    assert "#max_temp: 67" in disabled
    assert "#smooth_time: 1.5" in disabled
    assert "Next section description" not in disabled
    assert "max_temp: 95" not in disabled
    source.write_bytes(path.read_bytes())
    path.write_bytes(template.encode())
    enable = cli("tools/ace_cfg_tool.py", "temps", path, "2", source, disable.stdout.strip())
    assert enable.returncode == 0, enable.stderr
    assert block in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("before,after,comment,translated", [
    ("en", "zh-CN", "no change", "无变化"),
    ("zh-CN", "en", "无变化", "no change"),
])
def test_sensor_signature_after_language_and_count_change(tmp_path, before, after, comment, translated):
    template = (ROOT / "config/acepro_setting.cfg").read_bytes()
    new = tmp_path / "settings.cfg"
    old = tmp_path / "old.cfg"
    new.write_bytes(template)
    fresh = cli("tools/ace_cfg_tool.py", "temps", new, "2", "-", "legacy", before)
    assert fresh.returncode == 0, fresh.stderr
    previous = new.read_text(encoding="utf-8").replace(
        "ace_instance: 1\n", f"ace_instance: 1\n# {comment}\n")
    old.write_bytes(previous.encode())
    new.write_bytes(template)
    disable = cli("tools/ace_cfg_tool.py", "temps", new, "1", old, fresh.stdout.strip(), after)
    assert disable.returncode == 0, disable.stderr
    assert f"## {translated}\n" in new.read_text(encoding="utf-8")
    old.write_bytes(new.read_bytes())
    new.write_bytes(template)
    reconnect = cli("tools/ace_cfg_tool.py", "temps", new, "2", old, disable.stdout.strip(), before)
    assert reconnect.returncode == 0, reconnect.stderr
    assert new.read_text(encoding="utf-8") == previous


@pytest.mark.parametrize("managed", ["legacy", "none"])
def test_missing_and_indented_disabled_sections_survive_updates(tmp_path, managed):
    template = (ROOT / "config/acepro_setting.cfg").read_text(encoding="utf-8")
    old = tmp_path / "old.cfg"
    new = tmp_path / "new.cfg"
    old.write_bytes(template.split("#[temperature_sensor acepro_temp_3]")[0].replace(
        "#[temperature_sensor acepro_temp_2]", "  #[temperature_sensor acepro_temp_2]").replace(
        "#ace_instance: 1", "#ace_instance: 1  # keep off").encode())
    new.write_bytes(template.encode())
    result = cli("tools/ace_cfg_tool.py", "temps", new, "3", old, managed)
    assert result.returncode == 0, result.stderr
    text = new.read_text(encoding="utf-8")
    assert "  #[temperature_sensor acepro_temp_2]" in text
    assert "#ace_instance: 1  # keep off" in text
    assert "temperature_sensor acepro_temp_3" not in text
    assert result.stdout.strip() == "none"
