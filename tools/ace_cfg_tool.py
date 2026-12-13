#!/usr/bin/env python3
"""Small config editor used by installer.sh. It only touches the files you name.

  ace_cfg_tool.py get      FILE SECTION KEY            print the value (exit 1 if missing)
  ace_cfg_tool.py set      FILE SECTION KEY VALUE      change a "key: value" line (keeps the trailing comment)
  ace_cfg_tool.py comment  FILE SECTION [NOTE]         comment out a section (up to the next blank line)
  ace_cfg_tool.py carry    OLD NEW                     copy your values from OLD into NEW (NEW is rewritten)
  ace_cfg_tool.py temps    NEW COUNT OLD AUTO [LANG]   stage ACE temperature sensors and optionally localize NEW (OLD = '-' for a fresh install)
  ace_cfg_tool.py servo    OLD                         print the [servo servo_wipe] block found in OLD
  ace_cfg_tool.py hooks    TEMPLATE TARGET OUT ENCODER [SKIP [SERVO]]  put the ACE lines at the TOP of each Simple AF hook macro
                                                       (TARGET = your file or '-'; ENCODER 1|0; SKIP = macros defined elsewhere)
  ace_cfg_tool.py unhooks  TEMPLATE TARGET OUT         take the ACE lines out of your hooks file (prints EMPTY if nothing else is left)
  ace_cfg_tool.py rmsection FILE SECTION               delete a section (header up to the next blank line or section)
  ace_cfg_tool.py diffvals OLD NEW                     list the values CARRY would copy: "section: key: old -> new"
  ace_cfg_tool.py hooknames TEMPLATE                   list the hook macros of the template
  ace_cfg_tool.py hookcmds TEMPLATE NAME               list the ACE commands the template puts in one hook

"Option lines" are the unindented "key: value" or "key = value" lines. Indented lines (macro code,
multi-line values) are never read or changed by get/set/carry.
"""
import hashlib
import os
import re
import runpy
import sys

_HELP = """配置文件工具。可在子命令前加 --lang en。仅操作指定文件，缩进行不参与 get/set/carry。
  get FILE SECTION KEY                 输出值（缺失返回 1）
  set FILE SECTION KEY VALUE           修改值并保留行尾注释
  comment FILE SECTION [NOTE]          注释指定段至下一空行
  carry OLD NEW                        将原有设置复制到 NEW（重写 NEW）
  temps NEW COUNT OLD AUTO [LANG]      暂存 ACE 温度传感器，可选 zh-CN 或 en 翻译 NEW（新装时 OLD 传 -）
  servo OLD                            输出 [servo servo_wipe] 段
  hooks TEMPLATE TARGET OUT ENCODER [SKIP [SERVO]]  将 ACE 行插入 Simple AF 钩子顶部
                                       TARGET 可为 -，ENCODER 取 1 或 0，SKIP 指已在其他文件定义的宏
  unhooks TEMPLATE TARGET OUT          移除钩子中的 ACE 行（无剩余内容输出 EMPTY）
  rmsection FILE SECTION               删除指定段至下一空行或段
  diffvals OLD NEW                     列出 carry 会复制的值
  hooknames TEMPLATE                   列出钩子宏
  hookcmds TEMPLATE NAME               列出指定钩子中的 ACE 命令
"""
_LANG = os.environ.get("ACE_LANG", "zh-CN")


def tr(en, zh):
    return zh if _LANG == "zh-CN" and zh else en


HEADER = re.compile(r"^\[(.+?)\]\s*(?:[#;].*)?$")
OPTION = re.compile(r"^([A-Za-z_][^:=\s]*)(\s*[:=]\s*)(.*?)((?:\s+[#;].*)?)$")


def read(path):
    with open(path, encoding="utf-8", errors="surrogateescape") as fh:
        return fh.read().split("\n")


def write(path, lines):
    with open(path, "w", encoding="utf-8", errors="surrogateescape") as fh:
        fh.write("\n".join(lines))


def sections(lines):
    """Yield (section_name, option_dict{key: line_index}) for every section."""
    cur, opts = None, {}
    for i, line in enumerate(lines):
        h = HEADER.match(line) if line[:1] == "[" else None
        if h:
            if cur is not None:
                yield cur, opts
            cur, opts = h.group(1).strip(), {}
            continue
        if cur is not None and line[:1] not in (" ", "\t", "#", ";", ""):
            m = OPTION.match(line)
            if m:
                opts.setdefault(m.group(1), i)
    if cur is not None:
        yield cur, opts


def find(lines, section, key):
    for name, opts in sections(lines):
        if name == section and key in opts:
            return opts[key]
    return None


def cmd_get(f, section, key):
    lines = read(f)
    i = find(lines, section, key)
    if i is None:
        return 1
    print(OPTION.match(lines[i]).group(3))
    return 0


def cmd_set(f, section, key, value):
    lines = read(f)
    i = find(lines, section, key)
    if i is None:
        sys.stderr.write(tr("not found: [%s] %s in %s\n", "找不到 [%s] %s，文件 %s\n") % (section, key, f))
        return 2
    m = OPTION.match(lines[i])
    comment = m.group(4)
    lines[i] = "%s%s%s%s" % (m.group(1), m.group(2), value, comment)
    write(f, lines)
    return 0


def cmd_comment(f, section, note=""):
    lines = read(f)
    start = None
    for i, line in enumerate(lines):
        h = HEADER.match(line) if line[:1] == "[" else None
        if h and h.group(1).strip() == section:
            start = i
            break
    if start is None:
        sys.stderr.write(tr("section not found: [%s] in %s\n", "找不到配置段 [%s]，文件 %s\n") % (section, f))
        return 2
    end = start
    while end < len(lines) and lines[end].strip() != "" and not (end > start and lines[end][:1] == "["):
        end += 1
    block = ["#" + l if l.strip() else l for l in lines[start:end]]
    prefix = ["# " + note] if note else []
    lines[start:end] = prefix + block
    write(f, lines)
    return 0


def cmd_carry(old, new):
    o, n = read(old), read(new)
    old_map = {}
    for name, opts in sections(o):
        old_map.setdefault(name, {}).update({k: o[i] for k, i in opts.items()})
    carried = 0
    for name, opts in list(sections(n)):
        for key, i in opts.items():
            line = old_map.get(name, {}).get(key)
            if line is not None and line != n[i]:
                n[i] = line
                carried += 1
    write(new, n)
    print(carried)
    return 0


TEMP_HEADER = re.compile(r"^\s*(?:[;#]+\s*)?\[temperature_sensor\s+acepro_temp_([123])\]\s*(?:[#;].*)?$")


def temp_blocks(lines):
    """Locate the three bundled temperature sections, including disabled ones."""
    result = {}
    for start, line in enumerate(lines):
        header = TEMP_HEADER.match(line)
        if not header:
            continue
        number = header.group(1)
        if number in result:
            raise ValueError(tr("Duplicate ACE temperature section: ", "ACE 温度配置段重复：") + number)
        end = start + 1
        # Blank lines can separate options within a Klipper section. Stop at
        # the next real or commented header, retaining everything through the
        # last option but not the next section's introductory comments.
        for i in range(start + 1, len(lines)):
            body = lines[i].lstrip("#; \t")
            if HEADER.match(body):
                break
            if OPTION.match(body):
                end = i + 1
        result[number] = (start, end)
    return result


def temp_signature(block):
    # A user may edit a disabled sensor while it is disconnected. Never
    # uncomment the edited text as if it were still our generated block.
    return hashlib.sha256("\n".join(block).encode("utf-8", "surrogateescape")).hexdigest()


def cmd_temps(new, count, old, managed, language=None):
    """Preserve existing sensor sections, including custom limits and options.

    Pre-fix installs had the exact, disabled stock blocks even for units in use.
    After migration, only re-enable blocks the installer itself disabled.
    """
    count = count.strip()
    if not count.isdigit() or int(count) < 1:
        raise ValueError(tr("Invalid ace_count: ", "无效的 ace_count：") + count)
    if language not in (None, "en", "zh-CN"):
        raise ValueError(tr("Invalid language: ", "无效的语言：") + language)
    lines = read(new)
    previous = read(old) if old != "-" else []
    existing = temp_blocks(previous)
    template = temp_blocks(lines)
    if set(template) != {"1", "2", "3"}:
        raise ValueError(tr("Incomplete ACE temperature template", "ACE 温度配置模板不完整"))
    disabled = []
    for number in sorted(template, key=template.get, reverse=True):
        start, end = template[number]
        stock = lines[start:end]
        block = stock
        if number in existing:
            a, b = existing[number]
            block = previous[a:b]
        elif old != "-":
            # A previously installed section has since been removed by hand.
            lines[start:end] = []
            continue

        if not block[0].lstrip().startswith("["):
            legacy_default = managed == "legacy" and block == stock
            if not legacy_default and temp_signature(block) not in managed.split(","):
                lines[start:end] = block
                continue
            # Undo only the leading '#' added by this installer or the template.
            block = [line[1:] if line.startswith("#") else line for line in block]
        if int(number) > int(count):
            block = ["#" + line if line else "" for line in block]
            disabled.append(number)
        lines[start:end] = block
    # Check previous fingerprints against the exact prior text above. Sign only
    # the rendered text below: a language switch may translate known comments.
    if language:
        helper = os.path.join(os.path.dirname(os.path.abspath(__file__)), "localize_config.py")
        localize = runpy.run_path(helper)
        lines = localize["render"](
            "\n".join(lines), language, localize["catalog"]("messages", language),
            localize["catalog"]("comments", language)
        ).split("\n")
    final = temp_blocks(lines)
    signatures = [temp_signature(lines[slice(*final[number])]) for number in disabled]
    write(new, lines)
    print(",".join(sorted(signatures)) or "none")
    return 0


def cmd_servo(old):
    lines = read(old)
    for i, line in enumerate(lines):
        if line.strip().startswith("[servo servo_wipe]") and line[:1] == "[":
            j = i
            while j < len(lines) and lines[j].strip() != "":
                j += 1
            print("\n".join(lines[i:j]))
            return 0
    return 1


ENCODER_CMDS = ("SFS_ENABLE_ACE_ENCODER", "SFS_DISABLE_ACE_ENCODER")


def _first_word(line):
    t = line.strip()
    if not t or t[0] in "#;" or t.startswith("{"):
        return ""
    return re.split(r"[\s#;]", t, maxsplit=1)[0]


def parse_hook_template(lines):
    """Return (header_lines, [(name, [item, ...])]). An item is {key, lines, encoder}."""
    header, macros, cur = [], [], None
    for line in lines:
        h = HEADER.match(line) if line[:1] == "[" else None
        if h:
            m = re.match(r"gcode_macro\s+(\S+)$", h.group(1).strip())
            cur = (m.group(1), []) if m else None
            if cur:
                macros.append(cur)
            continue
        if cur is None:
            header.append(line)
            continue
        if not line.strip() or line.strip() == "gcode:":
            continue
        cur[1].append(line)
    out = []
    for name, body in macros:
        items, blk = [], None
        for line in body:
            txt = line.rstrip()
            tags = set()
            m = re.search(r"\s*#@([A-Z,]+)\s*$", txt)
            if m:
                tags = set(m.group(1).split(","))
                txt = txt[: m.start()].rstrip()
                line = txt
            if blk is not None:
                blk["lines"].append(line.rstrip())
                if not blk["key"] and _first_word(line):
                    blk["key"] = _first_word(line)
                if "{% endif %}" in txt:
                    items.append(blk)
                    blk = None
                continue
            if txt.strip().startswith("{%"):
                blk = {"key": "", "lines": [line.rstrip()], "encoder": False, "top": False, "servo": False, "ifexists": False}
                continue
            items.append({"key": _first_word(txt), "lines": [txt.strip()], "encoder": "ENCODER" in tags,
                          "top": "TOP" in tags or "ENCODER" in tags, "servo": "SERVO" in tags,
                          "ifexists": "IFEXISTS" in tags})
        out.append((name, items))
    return header, out


def _indent_of(body):
    for line in body:
        if line.strip() and line.strip()[0] not in "#;" and line[:1] in " \t":
            return line[: len(line) - len(line.lstrip())]
    return "    "


def _render(item, indent):
    ls = item["lines"]
    if len(ls) == 1:
        return [indent + ls[0].strip()]
    base = len(ls[0]) - len(ls[0].lstrip())
    return [indent + l[base:] if l.strip() else l for l in ls]


def cmd_hooks(template, target, out, encoder, skip="", servo="1"):
    """Write the Simple AF hooks file: ACE lines go to the TOP of each hook macro.

    TARGET is your existing file ('-' if there is none). Everything in it that is not an ACE line is
    kept as it is; macros it lacks are added at the end. ENCODER is 1 or 0: with 0 the
    SFS_ENABLE/DISABLE_ACE_ENCODER lines are removed. SERVO is 1 or 0: with 0 no ZERO_OUT_SERVO line is
    added (existing ones stay). SKIP is a comma list of macros defined in another file (not touched).
    """
    keep_encoder = encoder == "1"
    keep_servo = servo == "1"
    skipped = set(x for x in skip.split(",") if x)
    header, macros = parse_hook_template(read(template))
    exists = target != "-" and os.path.exists(target)
    lines = read(target) if exists else []
    if not exists:
        while header and not header[-1].strip():
            header.pop()
        lines = [l for l in header] + [""]
    report = []

    def want(item):
        if item["encoder"] and not keep_encoder:
            return False
        if item["servo"] and not keep_servo:
            return False
        return True

    def find_macro(name):
        start = None
        for i, line in enumerate(lines):
            h = HEADER.match(line) if line[:1] == "[" else None
            if h and h.group(1).split() == ["gcode_macro", name]:
                start = i
                break
        if start is None:
            return None
        end = start + 1
        while end < len(lines) and not (lines[end][:1] == "[" and HEADER.match(lines[end])):
            end += 1
        return start, end

    for name, items in macros:
        if name in skipped:
            report.append(tr("SKIPPED %s (defined in another file)", "已跳过 %s（在其他文件中定义）") % name)
            continue
        found = find_macro(name)
        if found is None:
            use = [i for i in items if want(i) and not i["ifexists"]]
            if not any(i["key"] for i in use):
                continue
            if lines and lines[-1].strip():
                lines.append("")
            lines.append("[gcode_macro %s]" % name)
            lines.append("gcode:")
            for i in use:
                lines.extend(_render(i, "    "))
            lines.append("")
            report.append(tr("ADDED %s", "已添加 %s") % name)
            continue
        start, end = found
        gi = None
        for k in range(start + 1, end):
            if re.match(r"^gcode\s*:\s*(?:[#;].*)?$", lines[k]):
                gi = k
                break
        if gi is None:
            report.append(tr("SKIPPED %s (its gcode: line is not on its own)", "已跳过 %s（gcode: 没有独占一行）") % name)
            continue
        body = lines[gi + 1:end]
        indent = _indent_of(body)
        moved, added, removed = [], [], []
        top = []
        # lines that belong at the top, in the order the template lists them
        for item in items:
            if not item["top"]:
                continue
            cmd = item["key"]
            if not want(item):
                if item["encoder"]:                       # no encoder sensor: take the line out
                    gone = [l for l in body if _first_word(l) == cmd]
                    body = [l for l in body if _first_word(l) != cmd]
                    removed.extend([cmd] * len(gone))
                continue
            idx = next((n for n, l in enumerate(body) if _first_word(l) == cmd), None)
            if idx is not None:
                existing = body.pop(idx)
                if item["encoder"]:                       # encoder: no duplicates
                    body = [l for l in body if _first_word(l) != cmd]
                top.append(existing)
                moved.append(cmd)
            else:
                top.append(indent + item["lines"][0].strip())
                added.append(cmd)
        if not keep_encoder:                              # leftovers of the other direction
            for l in list(body):
                if _first_word(l) in ENCODER_CMDS:
                    body.remove(l)
                    removed.append(_first_word(l))
        # lines that are only added when missing (they keep their place if you have them)
        for item in items:
            if item["top"] or not item["key"] or not want(item):
                continue
            if not any(_first_word(l) == item["key"] for l in body + top):
                top.extend(_render(item, indent))
                added.append(item["key"])
        before = lines[gi + 1:end]
        if top + body == before:
            continue                                      # already as wanted: leave the file as it is
        lines[gi + 1:end] = top + body
        bits = []
        if added:
            bits.append(tr("added ", "已添加 ") + ", ".join(added))
        if moved:
            bits.append(tr("moved to top ", "已移至顶部 ") + ", ".join(moved))
        if removed:
            bits.append(tr("removed ", "已移除 ") + ", ".join(removed))
        report.append(tr("UPDATED %s: %s", "已更新 %s：%s") % (name, "; ".join(bits)))
    if not exists:
        text = "\n".join(lines).rstrip("\n") + "\n"
    else:
        text = "\n".join(lines)
    with open(out, "w", encoding="utf-8", errors="surrogateescape") as fh:
        fh.write(text)
    for r in report:
        print(r)
    return 0


ACE_HOOK_CMDS = ("ZERO_OUT_SERVO", "SFS_ENABLE_ACE_ENCODER", "SFS_DISABLE_ACE_ENCODER", "_ACE_ON_PAUSE", "_ACE_ON_RESUME")


def _code_text(line):
    return re.sub(r"\s+[#;].*$", "", re.sub(r"\s*#@[A-Z,]+\s*$", "", line)).strip()


def removed_here(removed, name):
    return any(r.startswith(name + ": ") for r in removed)


def cmd_unhooks(template, target, out):
    """Remove the ACE lines. A hook macro that is then empty is dropped. If only lines that the
    template itself carries are left (no lines of yours), print EMPTY: the file can go."""
    header, macros = parse_hook_template(read(template))
    names = set(n for n, _ in macros)
    template_text = set()
    for _, items in macros:
        for it in items:
            for l in it["lines"]:
                template_text.add(_code_text(l))
    lines = read(target)
    res, i, removed, user_lines, other = [], 0, [], 0, 0
    while i < len(lines):
        h = HEADER.match(lines[i]) if lines[i][:1] == "[" else None
        m = re.match(r"gcode_macro\s+(\S+)$", h.group(1).strip()) if h else None
        if not (m and m.group(1) in names):
            if h:
                other += 1
            res.append(lines[i])
            i += 1
            continue
        j = i + 1
        while j < len(lines) and not (lines[j][:1] == "[" and HEADER.match(lines[j])):
            j += 1
        block = lines[i:j]
        kept = []
        for l in block[1:]:
            if _first_word(l) in ACE_HOOK_CMDS:
                removed.append("%s: %s" % (m.group(1), _first_word(l)))
            else:
                kept.append(l)
        code = [l for l in kept if l.strip() and l.strip()[0] not in "#;" and not re.match(r"^gcode\s*:", l)]
        mine = sum(1 for l in code if _code_text(l) not in template_text)
        if not code:
            removed.append(tr("%s: (empty, removed)", "%s: （为空，已移除）") % m.group(1))
        elif mine == 0 and removed_here(removed, m.group(1)):
            removed.append(tr("%s: (only lines from the ACE template were left, removed)", "%s: （仅剩 ACE 模板行，已移除）") % m.group(1))
        else:
            res.extend([block[0]] + kept)
            user_lines += mine
        i = j
    if user_lines == 0 and other == 0 and not any(not l.strip() or l.strip()[0] in "#;" or True for l in []):
        print("EMPTY")
        return 0
    write(out, res)
    for r in removed:
        print("REMOVED " + r)
    return 0


def cmd_rmsection(f, section):
    lines = read(f)
    for i, line in enumerate(lines):
        h = HEADER.match(line) if line[:1] == "[" else None
        if h and h.group(1).strip() == section:
            end = i + 1
            while end < len(lines) and lines[end].strip() != "" and not (lines[end][:1] == "[" and HEADER.match(lines[end])):
                end += 1
            while end < len(lines) and lines[end].strip() == "":
                end += 1
            del lines[i:end]
            write(f, lines)
            return 0
    return 1


def cmd_diffvals(old, new):
    o, n = read(old), read(new)
    old_map = {}
    for name, opts in sections(o):
        old_map.setdefault(name, {}).update({k: o[i] for k, i in opts.items()})
    for name, opts in sections(n):
        for key, i in opts.items():
            line = old_map.get(name, {}).get(key)
            if line is not None and line != n[i]:
                ov = OPTION.match(line)
                nv = OPTION.match(n[i])
                print("%s: %s: %s -> %s" % (name.replace("gcode_macro ", ""), key,
                      ov.group(3) if ov else line.strip(), nv.group(3) if nv else n[i].strip()))
    return 0


def cmd_hooknames(template):
    for name, items in parse_hook_template(read(template))[1]:
        print(name)
    return 0


def cmd_hookcmds(template, name):
    for n, items in parse_hook_template(read(template))[1]:
        if n == name:
            print(", ".join(i["key"] for i in items if i["key"]))
    return 0


def main(argv):
    global _LANG
    if argv[1:2] == ["--lang"]:
        if len(argv) < 3 or argv[2] not in ("zh-CN", "en"):
            sys.stderr.write("--lang zh-CN | en\n")
            return 64
        _LANG = argv[2]
        argv = argv[:1] + argv[3:]
    if argv[1:2] in (["--help"], ["-h"]):
        print(tr(__doc__, _HELP))
        return 0
    if len(argv) < 2:
        sys.stderr.write(tr(__doc__, _HELP))
        return 64
    c, a = argv[1], argv[2:]
    try:
        if c == "get" and len(a) == 3:
            return cmd_get(*a)
        if c == "set" and len(a) == 4:
            return cmd_set(*a)
        if c == "comment" and len(a) in (2, 3):
            return cmd_comment(*a)
        if c == "carry" and len(a) == 2:
            return cmd_carry(*a)
        if c == "temps" and len(a) in (4, 5):
            return cmd_temps(*a)
        if c == "servo" and len(a) == 1:
            return cmd_servo(*a)
        if c == "hooks" and len(a) in (4, 5, 6):
            return cmd_hooks(*a)
        if c == "unhooks" and len(a) == 3:
            return cmd_unhooks(*a)
        if c == "rmsection" and len(a) == 2:
            return cmd_rmsection(*a)
        if c == "diffvals" and len(a) == 2:
            return cmd_diffvals(*a)
        if c == "hooknames" and len(a) == 1:
            return cmd_hooknames(*a)
        if c == "hookcmds" and len(a) == 2:
            return cmd_hookcmds(*a)
    except (OSError, ValueError) as exc:
        sys.stderr.write("%s\n" % exc)
        return 66
    sys.stderr.write(tr(__doc__, _HELP))
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv))
