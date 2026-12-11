from __future__ import annotations

import re

from shared.models import ExtractedTextSource, SourceParagraph
from shared.source_boundaries import SOURCE_BOUNDARY_TOKEN_RE


SHARED_SPOKEN_ANCHOR_RE = re.compile(
    r"(?P<prefix>(?:<\$[^>]+>\s*)?(?:<X>\s*)?)<ICE-(?P<country>[A-Z]+):(?P<file_code>[^#>]+)#(?P<utterance>X?\d+):(?P<part>\d+)(?::(?P<speaker>[^>:\s]+))?>",
    re.IGNORECASE,
)
SHARED_WRITTEN_ANCHOR_RE = re.compile(
    r"<ICE-(?P<country>[A-Z]+):(?P<file_code>[^#>]+)#(?P<utterance>X?\d+):(?P<part>\d+)(?::(?P<speaker>[^>:\s]+))?>",
    re.IGNORECASE,
)
WRITTEN_BLOCK_RE = re.compile(r"(?is)<h>\s*.*?</h>|<p>\s*.*?</p>")
# <I>...</I> wraps one subtext in the raw ICE sources. Case-sensitive on purpose: a
# lowercase <i> would be an italics tag, not a subtext boundary.
SUBTEXT_OPEN_RE = re.compile(r"<I>")


def split_subtext_blocks(raw_text: str) -> list[tuple[str, str]]:
    """Split raw text at each <I> into (subtext_id, block_text) pairs, in source order.

    For extractors whose own unit markers don't carry the subtext (Ireland's
    <S1A-001$A> speaker / <W1A-001$A> markers, Jamaica's <$A> speakers). Text before
    the first <I> (e.g. Ireland's "<W1A-001 title>" header) is kept on the first
    block. The id is the subtext field of the block's first <ICE-XX:file#unit:subtext>
    anchor, so it matches the shared extractors' anchor-derived part keys; if the file
    has anchors but a block has none, the block continues the previous subtext (same
    as the shared extractors attaching anchor-less text to the preceding part). Files
    with no anchors at all (Ireland) number blocks 1, 2, 3... by position."""
    starts = [match.start() for match in SUBTEXT_OPEN_RE.finditer(raw_text)]
    if not starts:
        return [("1", raw_text)] if raw_text.strip() else []
    bounds = [0, *starts[1:], len(raw_text)]
    has_anchors = SHARED_WRITTEN_ANCHOR_RE.search(raw_text) is not None
    blocks: list[tuple[str, str]] = []
    for position, (start, end) in enumerate(zip(bounds, bounds[1:]), start=1):
        block_text = raw_text[start:end]
        if not has_anchors:
            subtext_id = str(position)
        else:
            anchor = SHARED_WRITTEN_ANCHOR_RE.search(block_text)
            subtext_id = anchor.group("part") if anchor else (blocks[-1][0] if blocks else "1")
        blocks.append((subtext_id, block_text))
    return blocks


# "<$A>", "<$ZD>", "<$B?>": speaker markers in the spoken sources.
SPEAKER_MARKER_RE = re.compile(r"<\$(?P<speaker>[^>\s]+)\s*>")


def normalize_speaker(raw: str | None) -> str:
    """Speaker as written into sentence ids: letters only, lower case ("B?" -> "b",
    "Z2" -> "z", "CH" -> "ch"); "" where there are no letters ("?")."""
    return re.sub(r"[^a-z]", "", (raw or "").lower())


def retained_prefix(prefix: str) -> str:
    if not prefix:
        return ""
    tokens = re.findall(r"<[^<>]+>", prefix)
    retained = [token for token in tokens if not token.startswith("<$")]
    return " ".join(retained).strip() + (" " if retained else "")


def extract_written_part_segments(raw_text: str) -> list[tuple[str, str]]:
    matches = list(SHARED_WRITTEN_ANCHOR_RE.finditer(raw_text))
    if not matches:
        return [("1", raw_text)] if raw_text.strip() else []
    parts: list[tuple[str, int, int]] = []
    current_part = matches[0].group("part")
    current_start = matches[0].start()
    for index in range(1, len(matches)):
        next_part = matches[index].group("part")
        if next_part != current_part:
            parts.append((current_part, current_start, matches[index].start()))
            current_part = next_part
            current_start = matches[index].start()
    parts.append((current_part, current_start, len(raw_text)))
    parts = [
        (part, _include_subtext_prefix(raw_text, parts[index - 1][1] if index else 0, start), end)
        for index, (part, start, end) in enumerate(parts)
    ]
    # A part that now starts earlier takes those characters away from the previous part.
    parts = [
        (part, start, parts[index + 1][1] if index + 1 < len(parts) else end)
        for index, (part, start, end) in enumerate(parts)
    ]
    return [(part, raw_text[start:end]) for part, start, end in parts]


# "<I> <X><centre><ICE-NZ:W2A-024#1:1>": an extra-corpus span (often a whole chapter
# opening, closed many units later) that opens just before a part's first ICE tag.
# Without this, the <X> falls before the part (dropped, or left in the previous subtext)
# and the whole span loses its <surplus> marking.
EXTRA_CORPUS_PREFIX_RE = re.compile(r"<X>(?:\s*<[^/<>][^<>]*>)*\s*$")


def _include_extra_corpus_prefix(raw_text: str, anchor_start: int) -> int:
    match = EXTRA_CORPUS_PREFIX_RE.search(raw_text, max(0, anchor_start - 200), anchor_start)
    return match.start() if match else anchor_start


def _include_subtext_prefix(raw_text: str, search_from: int, anchor_start: int) -> int:
    """Start a part at the <I> that opens its subtext, not at its first ICE tag.

    Material between <I> and the first ICE tag belongs to the new subtext:
    "</I> <I> <h> February 28, 1994 <p> <ICE-CAN:W1B-001#89:4>" (a heading with no unit
    marker of its own) or "<I> <h> <ICE-HK:W2B-027#1:1> ... </h>". Starting at the ICE tag
    left it at the end of the previous subtext (or dropped it, for the first part), and
    the new subtext then began with an unmatched </h>. `search_from` is the previous
    part's start (0 for the first part): any <I> after it opens a later subtext. Without
    an <I> there, a directly preceding <X> is still included."""
    opener = None
    for match in SUBTEXT_OPEN_RE.finditer(raw_text, search_from, anchor_start):
        opener = match
    if opener is not None:
        return opener.start()
    return _include_extra_corpus_prefix(raw_text, anchor_start)


def extract_written_blocks(part_text: str) -> list[str]:
    blocks: list[str] = []
    last = 0
    for match in WRITTEN_BLOCK_RE.finditer(part_text):
        gap = part_text[last:match.start()]
        if gap.strip():
            blocks.append(gap)
        block = match.group(0)
        if block.lstrip().lower().startswith("<p>"):
            block = SourceParagraph(re.sub(r"(?is)^<p>\s*|\s*</p>$", "", block))
        blocks.append(block)
        last = match.end()
    tail = part_text[last:]
    if tail.strip():
        blocks.append(tail)
    return blocks


def group_dicts_in_order(items: list[dict[str, str]], key_name: str) -> list[tuple[str, list[dict[str, str]]]]:
    groups: list[tuple[str, list[dict[str, str]]]] = []
    seen: dict[str, list[dict[str, str]]] = {}
    order: list[str] = []
    for item in items:
        key = item[key_name]
        if key not in seen:
            seen[key] = []
            order.append(key)
        seen[key].append(item)
    for key in order:
        groups.append((key, seen[key]))
    return groups


def note_for_units(units: list[ExtractedTextSource]) -> str:
    part_order = [unit.part_key for unit in units]
    paragraph_count = sum(len(unit.raw_paragraphs) for unit in units)
    return f"parts={','.join(part_order) if part_order else 'none'}; paragraphs={paragraph_count}"


# Opening tags that belong to the unit after them when they sit directly before its
# marker: "<X> <ICE-JA:S1A-001#5:1:A>" opens an extra-corpus span for unit 5, not for
# the end of unit 4 (the same prefix shared_spoken.py moves along with the anchor).
UNIT_PREFIX_RE = re.compile(r"(?:(?:<X>|<\d*[\[{]\s*\d*>)\s*)+$")


EXTRA_CORPUS_SPAN_TAG_RE = re.compile(r"<(/?)X>")
# Opening tags that belong to the following unit rather than ending the previous one:
# paragraph/heading starts, speaker tags, <X> and overlap openers.
NEXT_UNIT_PREFIX_RE = re.compile(r"(?:\s|<p>|<h>|<\$[^>]+>|<X>|<\d*[\[{]\s*\d*>)+$", re.IGNORECASE)
TRAILING_SUBTEXT_CLOSE_RE = re.compile(r"\s*</I>\s*$")


def wrap_unmarked_extra_corpus_units(text: str) -> str:
    """Wrap X-numbered units (<ICE-JA:S1B-077#X4:1:A>) that sit outside any <X> span.

    ICE_Jamaica marks extra-corpus units only by the X in the unit number in about 5,000
    units -- mostly the tail of a text beyond its sampled length -- where every other
    component also wraps them in <X>...</X>. Each run of such units gets one <X> before
    its first marker and a </X> where the last one ends (before the next unit's opening
    prefix, or before the closing </I>).
    """
    markers = list(SOURCE_BOUNDARY_TOKEN_RE.finditer(text))
    insertions: list[tuple[int, str]] = []
    depth = 0
    position = 0
    run_open = False
    for marker in markers:
        for tag in EXTRA_CORPUS_SPAN_TAG_RE.finditer(text, position, marker.start()):
            depth = max(depth + (-1 if tag.group(1) else 1), 0)
        previous_marker_start, position = position, marker.start()
        unmarked_extra = "#X" in marker.group(0).upper() and depth == 0
        if unmarked_extra and not run_open:
            insertions.append((marker.start(), "<X>"))
            run_open = True
        elif not unmarked_extra and run_open:
            prefix = NEXT_UNIT_PREFIX_RE.search(text, previous_marker_start, marker.start())
            insertions.append((prefix.start() if prefix else marker.start(), "</X>"))
            run_open = False
    if run_open:
        tail = TRAILING_SUBTEXT_CLOSE_RE.search(text)
        insertions.append((tail.start() if tail else len(text.rstrip()), "</X>"))
    for offset, tag in reversed(insertions):
        text = text[:offset] + tag + text[offset:]
    return text


def split_turn_into_units(turn_text: str) -> list[str]:
    """Split one speaker turn into one paragraph per text unit.

    Ireland (<#>) and Jamaica (<ICE-JA:...>) spoken mark speaker turns separately from
    text units, and a turn usually holds several units. Every other spoken component
    has one paragraph per unit, so split before each unit marker. Text before the first
    marker stays with the first unit.
    """
    markers = list(SOURCE_BOUNDARY_TOKEN_RE.finditer(turn_text))
    if len(markers) < 2:
        return [turn_text]
    units: list[str] = []
    start = 0
    for marker in markers[1:]:
        cut = marker.start()
        prefix = UNIT_PREFIX_RE.search(turn_text, start, cut)
        if prefix is not None:
            cut = prefix.start()
        units.append(turn_text[start:cut])
        start = cut
    units.append(turn_text[start:])
    return [unit for unit in units if unit.strip()]
