#!/usr/bin/env python3
"""Translate only known Klipper display lines and comments in staged .cfg files."""
import argparse
import json
from pathlib import Path
import re
import runpy

COMMENT = re.compile(r"(?<!\S)[#;]+\s*([^\r\n]+)")
LANGUAGE = re.compile(r"^(language\s*[:=]\s*)(?:zh-CN|en)(?=\s|$)")


def catalog(name, language):
    path = Path(__file__).with_name("config_" + name + ".zh-CN.json")
    entries = json.loads(path.read_text(encoding="utf-8"))
    table = {key: value for key, value in entries.items() if value}
    if language == "en":
        return {value: key for key, value in table.items()}
    return table


def render(text, language, messages, comments):
    """Do not interpret G-code, expand Jinja or replace parts of custom messages."""
    out = []
    ace = False
    for line in text.splitlines(keepends=True):
        if line.startswith("["):
            ace = line.startswith("[ace]")
        elif ace:
            line = LANGUAGE.sub(lambda m: m[1] + language, line)
        # The installer may have commented out a sensor block.
        source = line.lstrip(" \t#;").rstrip()
        if source in messages:
            line = line.replace(source, messages[source], 1)
        else:
            match = COMMENT.search(line)
            if match:
                comment = match[1].strip()
                if comment in comments:
                    line = line[:match.start(1)] + line[match.start(1):].replace(
                        comment, comments[comment], 1)
        out.append(line)
    return "".join(out)


def main():
    language = argparse.ArgumentParser(add_help=False)
    language.add_argument("--lang", choices=("zh-CN", "en"), default="zh-CN",
                          help="语言 / Language")
    zh = language.parse_known_args()[0].lang == "zh-CN"
    helper = Path(__file__).resolve().with_name("cli_i18n.py")
    parser_type = argparse.ArgumentParser
    if zh and helper.is_file():
        parser_type = runpy.run_path(str(helper))["ChineseParser"]
    parser = parser_type(parents=[language],
                         description="生成指定语言的配置" if zh else "Render localized configuration")
    output = parser.add_mutually_exclusive_group(required=True)
    output.add_argument("--output-dir", type=Path, help="新文件目录" if zh else "Output directory")
    output.add_argument("--in-place", action="store_true",
                        help="原位更新，仅用于暂存模板" if zh else "Update staged templates in place")
    parser.add_argument("files", type=Path, nargs="+", help="配置模板" if zh else "Configuration templates")
    args = parser.parse_args()
    messages = catalog("messages", args.lang)
    comments = catalog("comments", args.lang)
    if args.output_dir:
        args.output_dir.mkdir(parents=True, exist_ok=True)
    for path in args.files:
        if path.suffix != ".cfg" or not path.is_file() or path.is_symlink():
            parser.error(("配置文件无效：" if zh else "Invalid .cfg file: ") + str(path))
        result = render(path.read_bytes().decode("utf-8"), args.lang, messages, comments)
        if args.output_dir:
            target = args.output_dir / path.name
            try:
                with target.open("xb") as out:
                    out.write(result.encode("utf-8"))
            except FileExistsError:
                parser.error(("文件已存在：" if zh else "File exists: ") + str(target))
        else:
            path.write_bytes(result.encode("utf-8"))


if __name__ == "__main__":
    main()
