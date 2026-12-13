"""ACE driver UI language, configured once per Klipper [ace] section."""

from .zh_cn import MESSAGES

_language = "en"


def configure(config):
    # Old installations have no language option. Keep their output unchanged.
    global _language
    _language = config.getchoice("language", {"zh-CN": "zh-CN", "en": "en"}, "en")


def tr(source, *args):
    """Translate a literal template, never data, state keys or a whole G-code command."""
    if _language == "zh-CN":
        translated = MESSAGES.get(source)
        if translated:
            if not args:
                return translated
            try:
                return translated.format(*args)
            except (IndexError, KeyError, ValueError):
                pass
    return source.format(*args) if args else source
