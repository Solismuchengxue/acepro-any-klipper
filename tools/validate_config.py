#!/usr/bin/env python3
"""Check a Klipper config tree before Klipper is restarted.

Used by installer.sh (--check and the install step) and runnable by hand:

    python3 tools/validate_config.py ~/printer_data/config/printer.cfg [--profile saf|klipper|kalico]

What it checks (it never changes anything):
  * every [include ...] exists (wildcards may match nothing)
  * every G-code template is valid Jinja (same delimiters Klipper uses)
  * the same macro defined in more than one file (shown as a note: the later file wins)
  * servo_enable and the [servo servo_wipe] section agree
  * Kalico/Simple AF: heaters and pid_profile sections that have no "control:" line

Exit code: 0 = no errors (warnings are fine), 1 = at least one error.
It needs Python 3.6+; Jinja2 is used when installed (Klipper's own Python has it).
"""
import argparse
import configparser
import glob
import os
import re
import runpy
import sys

_LANG = os.environ.get("ACE_LANG", "zh-CN")


def tr(en, zh):
    return zh if _LANG == "zh-CN" and zh else en


try:
    import jinja2
except ImportError:  # the Jinja check is skipped, everything else still runs
    jinja2 = None

AUTOSAVE_MARK = "#*# <---------------------- SAVE_CONFIG ---------------------->"


class Result:
    def __init__(self, codes=False):
        self.codes = codes
        self.errors, self.warnings, self.notes = [], [], []


def read_config_lines(path):
    """Return the lines of a config file with the SAVE_CONFIG block un-commented."""
    out, in_auto = [], False
    with open(path, encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            line = raw.rstrip("\n")
            if line.strip() == AUTOSAVE_MARK:
                in_auto = True
                continue
            if in_auto and line.startswith("#*#"):
                line = line[4:] if line.startswith("#*# ") else line[3:]
            out.append(line)
    return out


def collect(path, res, seen=None, depth=0):
    """Follow [include] lines. Yield (file, section, option, value, first_line_no)."""
    seen = seen if seen is not None else set()
    real = os.path.realpath(path)
    if real in seen or depth > 20:
        return []
    seen.add(real)
    items = []
    try:
        lines = read_config_lines(path)
    except OSError as exc:      # unreadable file or a broken symlink: report it, do not crash
        res.errors.append(tr("%s  cannot be read (%s)", "%s  无法读取（%s）") % (path, exc.strerror or exc))
        return []
    base = os.path.dirname(path)
    section = None
    cur = None  # (option, [value lines], line_no)

    def flush():
        nonlocal cur
        if cur and section is not None:
            val = "\n".join(cur[1])
            if cur[0] not in ("gcode", "description"):     # inline comments, like Klipper does
                val = re.sub(r"\s+[#;].*$", "", val).strip()
            items.append((path, section, cur[0], val, cur[2]))
        cur = None

    for no, line in enumerate(lines, 1):
        stripped = line.strip()
        if not stripped or stripped[0] in "#;":
            if cur and line[:1] in " \t":      # a comment inside a multi-line value
                cur[1].append(line)
            continue
        m = re.match(r"^\[(.+?)\]\s*(?:[#;].*)?$", line)
        if m and line[:1] not in " \t":
            flush()
            name = m.group(1).strip()
            if name.startswith("include "):
                spec = name[len("include "):].strip()
                target = os.path.join(base, os.path.expanduser(spec))
                hits = sorted(glob.glob(target))
                if not hits and not glob.has_magic(target):
                    res.errors.append(tr("%s:%d  [include %s] does not exist", "%s:%d  [include %s] 不存在") % (path, no, spec))
                for h in hits:
                    items.extend(collect(h, res, seen, depth + 1))
                section = None
            else:
                section = name
                items.append((path, section, None, None, no))
            continue
        if line[:1] in " \t" and cur:
            cur[1].append(line)
            continue
        m = re.match(r"^([^:=\s][^:=]*?)\s*[:=]\s*(.*)$", line)
        if m and section is not None:
            flush()
            cur = (m.group(1).strip(), [m.group(2)], no)
    flush()
    return items


def check_autosave(path, res):
    """Text below the SAVE_CONFIG marker that is not part of the block breaks the saved values."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().split("\n")
    except OSError:
        return
    marker = next((i for i, l in enumerate(lines) if l.strip() == AUTOSAVE_MARK), None)
    if marker is None:
        return
    for no, line in enumerate(lines[marker + 1:], marker + 2):
        if line.strip() and not line.startswith("#*#"):
            res.errors.append(("[ACE_SAVE_CONFIG] " if res.codes else "") +
                              tr("%s:%d  this line is BELOW the SAVE_CONFIG block, where Klipper ignores the saved values "
                              "(heater PID, offsets ...). Move it above the line '#*# <--- SAVE_CONFIG --->'.", "%s:%d  此行位于 SAVE_CONFIG 区块下方，Klipper 将忽略保存的加热器 PID、偏移量等。请移至 '#*# <--- SAVE_CONFIG --->' 上方。") % (path, no))
            return


def check_virtual_pins(items, res):
    """A 'virtual_pin:' pin only works if [virtual_pins] was loaded EARLIER in the config."""
    loaded = False
    for path, section, opt, val, no in items:
        if opt is None and section == "virtual_pins":
            loaded = True
        elif opt is not None and val and "virtual_pin:" in val and not loaded:
            res.errors.append(("[ACE_VIRTUAL_PIN] " if res.codes else "") +
                              tr("%s:%d  uses a virtual_pin before [virtual_pins] is loaded, so Klipper will say "
                              "\"Unknown pin chip name 'virtual_pin'\". Add [virtual_pins] near the top of printer.cfg, "
                              "above the first file that uses one.", "%s:%d  在加载 [virtual_pins] 前使用了 virtual_pin，Klipper 会报 \"Unknown pin chip name 'virtual_pin'\"。请在 printer.cfg 开头附近、首次引用前添加 [virtual_pins]。") % (path, no))
            return


def check_jinja(items, res):
    if jinja2 is None:
        res.notes.append(tr("Jinja2 not installed: G-code templates were not syntax-checked", "未安装 Jinja2，已跳过 G-code 模板语法检查"))
        return
    env = jinja2.Environment("{%", "%}", "{", "}", extensions=["jinja2.ext.do"])
    for path, section, opt, val, no in items:
        if opt is None or val is None:
            continue
        if not (section.startswith("gcode_macro") or section.startswith("delayed_gcode")):
            continue
        if opt != "gcode" and not opt.startswith("description"):
            continue
        # Klipper's config reader drops ' # comment' tails before it builds the template
        val = "\n".join(re.sub(r"\s+[#;].*$", "", l) for l in val.split("\n"))
        try:
            env.parse(val)
        except jinja2.TemplateSyntaxError as exc:
            res.errors.append(tr("%s:%d  [%s] %s: template error: %s", "%s:%d  [%s] %s: 模板错误：%s") % (path, no, section, opt, exc.message))


def check_duplicates(items, res):
    where = {}
    for path, section, opt, val, no in items:
        if opt is None and section.startswith("gcode_macro"):
            where.setdefault(section, []).append(path)
    for section, files in sorted(where.items()):
        uniq = []
        for f in files:
            if f not in uniq:
                uniq.append(f)
        if len(uniq) > 1:
            names = ", ".join(os.path.basename(f) for f in uniq)
            res.notes.append(("[ACE_DUPLICATE_MACRO] " if res.codes else "") +
                              tr("[%s] is defined in several files (%s). The one loaded last wins.", "[%s] 在多个文件中定义（%s），以最后加载的定义为准。") % (section, names))


def merged(items):
    cfg = {}
    for path, section, opt, val, no in items:
        d = cfg.setdefault(section, {})
        if opt is not None:
            d[opt] = val
    return cfg


def check_consistency(cfg, res, profile):
    vars_ = cfg.get("gcode_macro _ACE_VARS", {})
    en = vars_.get("variable_servo_enable")
    if en is not None:
        want = en.strip().lower() == "true"
        have = "servo servo_wipe" in cfg
        if want and not have:
            res.errors.append(tr("_ACE_VARS has variable_servo_enable: True but there is no [servo servo_wipe] "
                              "(acepro_servo.cfg missing?). Set it to False if you have no servo.", "_ACE_VARS 中 variable_servo_enable: True，但缺少 [servo servo_wipe] 段。请检查 acepro_servo.cfg，无舵机时设为 False。"))
        if have and not want:
            res.warnings.append(tr("[servo servo_wipe] is defined but variable_servo_enable is False", "已定义 [servo servo_wipe]，但 variable_servo_enable 为 False"))
    if "ace" not in cfg:
        res.errors.append(tr("There is no [ace] section: acepro_setting.cfg is not included", "未包含 acepro_setting.cfg，缺少 [ace] 段"))
    nozzle = [s for s in cfg if s in ("filament_switch_sensor filament_runout_nozzle",
                                      "filament_tracker filament_runout_nozzle")]
    if not nozzle:
        res.errors.append(tr("No toolhead filament sensor (filament_runout_nozzle). The ACE driver needs one.", "缺少 ACE 驱动必需的工具头耗材传感器 (filament_runout_nozzle)。"))
    if vars_.get("variable_positions_confirmed", "True").strip().lower() == "false":
        res.warnings.append(tr("Positions are still placeholders (variable_positions_confirmed: False). "
                            "Cutter, poop bucket and wipe moves will stop until you measure them.", "尚未确认位置 (variable_positions_confirmed: False)。测量前，切刀、废料桶和擦嘴移动会停止。"))
    if profile in ("kalico", "saf"):
        for s, opts in cfg.items():
            kind = s.split(" ")[0]
            if kind == "pid_profile" and "control" not in opts:
                res.errors.append(tr("[%s] has no control: line. Kalico stops with \"control has to be specified\".", "[%s] 缺少 control: 行，Kalico 将报 \"control has to be specified\" 并停止。") % s)
            elif (s in ("heater_bed", "extruder") or re.match(r"^extruder\d+$", s) or kind == "heater_generic") \
                    and "heater_pin" in opts and "control" not in opts and "pid_profile" not in " ".join(cfg):
                res.warnings.append(tr("[%s] has no control: line. Kalico needs one (watermark, pid, or mpc).", "[%s] 缺少 Kalico 需要的 control: 行（watermark、pid 或 mpc）。") % s)


def main():
    global _LANG
    language = argparse.ArgumentParser(add_help=False)
    language.add_argument("--lang", choices=("zh-CN", "en"), default=_LANG,
                          help="语言 / Language")
    _LANG = language.parse_known_args()[0].lang
    helper = os.path.join(os.path.dirname(os.path.realpath(__file__)), "cli_i18n.py")
    parser_type = argparse.ArgumentParser
    if _LANG == "zh-CN" and os.path.isfile(helper):
        parser_type = runpy.run_path(helper)["ChineseParser"]
    ap = parser_type(parents=[language], description=tr(__doc__, "只读检查 Klipper 配置、引用、模板、宏及舵机设置。错误返回 1，仅有警告时返回 0。"), formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("printer_cfg", help=tr("Path to printer.cfg", "printer.cfg 文件路径"))
    ap.add_argument("--profile", choices=["klipper", "kalico", "saf"], default="klipper",
                    help=tr("Printer software profile", "打印机软件类型，saf 表示 Simple AF"))
    ap.add_argument("--codes", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()
    res = Result(args.codes)
    if not os.path.isfile(args.printer_cfg):
        print(tr("ERROR: %s not found", "ERROR: 找不到 %s") % args.printer_cfg)
        return 1
    items = collect(args.printer_cfg, res)
    check_autosave(args.printer_cfg, res)
    check_virtual_pins(items, res)
    check_jinja(items, res)
    check_duplicates(items, res)
    check_consistency(merged(items), res, args.profile)
    for n in res.notes:
        print("note:    " + n)
    for w in res.warnings:
        print("warning: " + w)
    for e in res.errors:
        print("ERROR:   " + e)
    print(tr("%d error(s), %d warning(s)", "%d 个错误，%d 个警告") % (len(res.errors), len(res.warnings)))
    return 1 if res.errors else 0


if __name__ == "__main__":
    sys.exit(main())
