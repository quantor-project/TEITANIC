"""Symbol descriptions in <*> spans.

ICE India, Ireland and Jamaica describe characters the compilers could not type inside
<*> ... </*>, e.g. "John Thompson <*> ampersand </*> Sons" or "<*> pound sign </*> 400
million". Where the description names a character, the span is replaced by that
character before the text is tokenised, so the plain text keeps it ("John Thompson &
Sons", "£400 million"). Every other <*> span (layout such as "dotted line", "bullet
point", "four blank lines", decoration such as "star", "emblem", or a description too vague
to resolve) is left in place and dropped as a whole by the rule table (remove_span).
"""

from __future__ import annotations

import re

from shared.source_corrections import SourceCorrectionTracker

# Description (normalised by _normalise) -> character. Typos and spelling variants of
# the sources are listed explicitly.
SYMBOL_BY_DESCRIPTION = {
    # currency, commerce
    "pound sign": "£",
    "pound": "£",
    "symbol of pound": "£",
    "dollar sign": "$",
    "ampersand": "&",
    "ampsersand": "&",
    "agus sign": "⁊",  # Irish Tironian et ("agus" = "and"), ICE-Ireland letters
    "registered mark": "®",
    "dagger": "†",
    "hash sign": "#",
    "asterisk": "*",
    "sympol of telephone": "☎",
    "sign of telephone": "☎",
    "symbol of telephone": "☎",
    # arithmetic, relations
    "per cent sign": "%",
    "per cent": "%",
    "percent sign": "%",
    "plus sign": "+",
    "plus": "+",
    "minus sign": "−",
    "minus": "−",
    "dash sign": "–",
    "plus or minus sign": "±",
    "plus or minus": "±",
    "plus minus sign": "±",
    "+ -": "±",
    "equals sign": "=",
    "multiplication sign": "×",
    "mulltiplication sign": "×",
    "less than sign": "<",
    "is less than sign": "<",
    "less than": "<",
    "smaller than": "<",
    "greater than sign": ">",
    "greater than": ">",
    "less than or equal to sign": "≤",
    "equal to or less than": "≤",
    "approximate-sign": "≈",
    "aproximate-sign": "≈",
    "approxinate-sign": "≈",
    "aooroxinate-sign": "≈",
    "square-root": "√",
    "mathematical notation for therefore": "∴",
    "arrow": "→",
    "left arrow": "←",
    "1 circled": "①",
    # units
    "degree": "°",
    "degrees": "°",
    "degree sign": "°",
    "degrees sign": "°",
    "degrees centigrade": "°C",
    "degrees centigrade sign": "°C",
    "seconds": "″",
    "inch sign": "″",
    "inches sign": "″",
    # Greek letters (lower case: the contexts are δ14C, 1σ, 2θ, μl, λ, β-diketonates)
    "alpha sign": "α",
    "beta": "β",
    "beta sign": "β",
    "delta": "δ",
    "delta sign": "δ",
    "theta": "θ",
    "lambda": "λ",
    "ambda": "λ",
    "mu": "μ",
    "mu sign": "μ",
    "sigma": "σ",
    "pie": "π",
    # accented letters
    "e-acute": "é",
    "i-acute": "í",
    "u-umlaut": "ü",
    "o-umlaut": "ö",
    "&o-umlaut;": "ö",
    "&o-umlaut": "ö",
    "o-&ouml;aut": "ö",
}

SYMBOL_SPAN_RE = re.compile(r"<\*>([^<>]*)</\*>")
RULE_NAME = "residual_cleanup:symbol_description_to_character"

# "<", ">" and "&" would be read as markup or entities by the tokeniser, so they travel
# as private-use placeholders and are restored in restore_symbol_placeholders().
_PLACEHOLDER = {"<": "", ">": "", "&": ""}
_RESTORE = str.maketrans({value: key for key, value in _PLACEHOLDER.items()})


def _normalise(description: str) -> str:
    text = description.lower().strip().strip(",").strip()
    text = text.replace("`", "").replace("'", "")
    text = re.sub(r"\s*-\s*", "-", text)
    text = re.sub(r"\s+", " ", text)
    return "+ -" if text == "+-" else text


def symbol_for(description: str) -> str | None:
    return SYMBOL_BY_DESCRIPTION.get(_normalise(description))


def replace_symbol_descriptions(text: str, tracker: SourceCorrectionTracker | None = None) -> str:
    """Replace each <*> span that names a character with that character."""

    def replace(match: re.Match[str]) -> str:
        symbol = symbol_for(match.group(1))
        if symbol is None:
            return match.group(0)
        if tracker is not None:
            tracker.record_output_transformation(
                rule_name=RULE_NAME,
                before_text=text,
                start=match.start(),
                end=match.end(),
                interpreted_correction=f"replace symbol description with the character {symbol}",
                output_impact="the described character appears in the text instead of being dropped",
            )
        return "".join(_PLACEHOLDER.get(char, char) for char in symbol)

    return SYMBOL_SPAN_RE.sub(replace, text)


def restore_symbol_placeholders(text: str) -> str:
    return text.translate(_RESTORE)
