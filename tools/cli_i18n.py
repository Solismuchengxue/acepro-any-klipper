"""Simplified Chinese help for argparse without changing process-wide gettext."""
import argparse
import sys


class ChineseParser(argparse.ArgumentParser):
    def __init__(self, **kwargs):
        super().__init__(add_help=False, **kwargs)
        self.add_argument("-h", "--help", action="help", help="显示帮助并退出")

    @staticmethod
    def _headings(text):
        # Only translate argparse's headings. Arguments and values are opaque.
        return (text.replace("usage: ", "用法：", 1)
                .replace("\npositional arguments:", "\n位置参数：")
                .replace("\noptional arguments:", "\n选项：")
                .replace("\noptions:", "\n选项："))

    def format_help(self):
        return self._headings(super().format_help())

    def format_usage(self):
        return self._headings(super().format_usage())

    def error(self, message):
        self.print_usage(sys.stderr)
        # Keep the original parser diagnostic, including the exact invalid value.
        self.exit(2, f"{self.prog} 参数错误，请用 --help 核对参数和取值。\n{message}\n")
