from __future__ import annotations

import re
from collections import defaultdict

from extractors.common import SPEAKER_MARKER_RE, normalize_speaker
from shared.models import ExtractedTextSource, ExtractionResult, SourceFileRecord


# DATA/ICE-corpus/ICE_EA_Originals/iceea_raw.txt: one row per utterance/text, 6 tab-separated
# columns: fileID ("S1A001K"), "fileID:part:seq:speaker" ("S1A001K:0:2:B"), an internal id,
# char start, char len, text (raw markup preserved). Channel is the leading letter of
# fileID ("S"=spoken, "W"=written). Kenya and Tanzania are kept mixed in one corpus, as in
# the source; the trailing country letter ("K"/"T") stays in the file id, since the two
# countries reuse the same numbers (S1B001K and S1B001T both exist).
# 22 rows have a blank fileID column. 17 are empty. The other 5 hold texts whose ids do not
# fit the fileID format; the real id is written into the text as a marker in front of each
# text: "S2B002BT", "S2B041BT"/"S2B041CT", "W1B-BT1".."W1B-BT93" (93 business letters in one
# row), "W2B-GEN1T".."W2B-GEN8T". Blank-id rows are split at these markers and each piece
# becomes a subtext of the file the marker names (S2B041BT -> file S2B041T, subtext 2;
# W1B-BT7 -> file W1BBT, subtext 7; W2B-GEN3T -> file W2BGENT, subtext 3). A piece is never
# attached to the preceding row's file. Text in a blank-id row before any marker must be
# listed in UNMARKED_BLANK_ROW_TEXT, otherwise extraction fails.
CHANNEL_BY_PREFIX = {"S": "spoken", "W": "written"}

EMBEDDED_ID_RE = re.compile(
    r"\b(?:(?P<s_file>S[12][AB]\d{3})(?P<s_part>[A-Z])(?P<s_country>[KT])"
    r"|(?P<w_file>W[12][A-F])-(?P<w_cat>[A-Z]+)(?P<w_part>\d+)(?P<w_country>[KT]?))\b"
)

# Text before the first marker in a blank-id row, keyed by the preceding row's fileID.
# Value: (file id, subtext) to assign it to, or None to drop it. Each entry also gives the
# start of the text it expects, so a different text there is an error, not a silent match.
UNMARKED_BLANK_ROW_TEXT: dict[str, tuple[str, tuple[str, str] | None]] = {
    # First of three speeches; the next two are marked S2B041BT and S2B041CT, so this is
    # taken to be S2B041AT (no marker in the source).
    "S2B040K": ("<$B> Your Excellency Mr Chancellor", ("S2B041T", "1")),
    # Newsreader's sign-off ending the bulletin before S2B002BT (presumably S2B002AT),
    # which is not in iceea_raw.txt; only this line survived. Dropped.
    "S1B050T": ("<$A> Mary Mbele", None),
}

TAG_RE = re.compile(r"<[^>]*>")


def embedded_id_key(match: re.Match[str]) -> tuple[str, str]:
    """(file id, subtext) for an embedded id marker."""
    if match.group("s_file"):
        part = str(ord(match.group("s_part")) - ord("A") + 1)
        return f"{match.group('s_file')}{match.group('s_country')}", part
    file_id = f"{match.group('w_file')}{match.group('w_cat')}{match.group('w_country')}"
    return file_id, str(int(match.group("w_part")))


def split_blank_id_row(
    text: str, last_file_id: str | None, current: tuple[str, str] | None
) -> tuple[list[tuple[tuple[str, str], str]], tuple[str, str] | None]:
    """Split a blank-id row's text at embedded id markers into ((file id, subtext), text)
    pieces, plus the id of the last marker seen. `current` is that id from an earlier
    blank-id row of the same run (row 6779 is only "<$A> Mary Mbele S2B002BT <I>"; row
    6780 holds the S2B002BT text)."""
    pieces: list[tuple[tuple[str, str] | None, str]] = []
    position = 0
    key = current
    for match in EMBEDDED_ID_RE.finditer(text):
        pieces.append((key, text[position:match.start()]))
        key = embedded_id_key(match)
        position = match.end()
    pieces.append((key, text[position:]))

    result: list[tuple[tuple[str, str], str]] = []
    for piece_key, piece in pieces:
        if not TAG_RE.sub(" ", piece).strip():
            continue  # empty, or only markup such as a trailing "<I>"
        if piece_key is None:
            expected = UNMARKED_BLANK_ROW_TEXT.get(last_file_id or "")
            if expected is None or not piece.strip().startswith(expected[0]):
                raise ValueError(f"ICE-EA blank-id row after {last_file_id} has text without an id marker: {piece[:80]!r}")
            if expected[1] is None:
                continue
            piece_key = expected[1]
        result.append((piece_key, piece))
    return result, key


def extract_ea_master(record: SourceFileRecord, channel: str) -> ExtractionResult:
    grouped: dict[tuple[str, str], list[str]] = defaultdict(list)
    speakers: dict[tuple[str, str], list[str]] = defaultdict(list)
    order: list[tuple[str, str]] = []
    last_file_id: str | None = None
    embedded_current: tuple[str, str] | None = None
    embedded_seen: set[tuple[str, str]] = set()

    def add(file_id: str, part_key: str, raw_text: str, speaker: str = "") -> None:
        if CHANNEL_BY_PREFIX.get(file_id[:1]) != channel:
            return
        key = (file_id.lower(), part_key)
        if key not in grouped:
            order.append(key)
        grouped[key].append(preprocess_ea_markup(raw_text))
        # The row's speaker field ("S1A001K:0:2:B"); blank-id rows have none, so there it
        # is the first <$X> in the text.
        if not speaker:
            marker = SPEAKER_MARKER_RE.search(raw_text)
            speaker = marker.group("speaker") if marker else ""
        speakers[key].append(normalize_speaker(speaker))

    for line in record.raw_text.split("\n"):
        if not line.strip():
            continue
        columns = line.split("\t", 5)
        if len(columns) < 6:
            continue
        file_id, unit_ref, _internal_id, _start, _length, raw_text = columns
        if file_id:
            last_file_id = file_id
            embedded_current = None
            # Rows with a fileID have no subtext markup: the second field of
            # "S1A001K:0:2:B" is 0 for spoken and 4 for written, and only a couple of stray
            # rows differ, so each such file is a single subtext.
            unit_parts = unit_ref.split(":")
            add(file_id, "1", raw_text, unit_parts[3] if len(unit_parts) > 3 else "")
            continue

        pieces, last_marker = split_blank_id_row(raw_text, last_file_id, embedded_current)
        for key, piece in pieces:
            if key != embedded_current:
                if key in embedded_seen:
                    raise ValueError(f"ICE-EA embedded id {key} occurs twice")
                embedded_seen.add(key)
                embedded_current = key
            add(key[0], key[1], piece)
        if last_marker is not None and last_marker != embedded_current:
            if last_marker in embedded_seen:
                raise ValueError(f"ICE-EA embedded id {last_marker} occurs twice")
            embedded_seen.add(last_marker)
            embedded_current = last_marker

    text_sources = [
        ExtractedTextSource(
            source_path=record.source_path,
            canonical_file_id=canonical_file_id,
            part_key=part_key,
            raw_paragraphs=paragraphs,
            speakers=speakers[(canonical_file_id, part_key)] if channel == "spoken" else [],
        )
        for (canonical_file_id, part_key), paragraphs in ((key, grouped[key]) for key in order)
    ]
    notes = {
        record.source_path: (
            f"ea_master_rows={sum(len(source.raw_paragraphs) for source in text_sources)}; "
            f"derived_texts={len(text_sources)}; channel={channel}"
        )
    }
    return ExtractionResult(text_sources=text_sources, notes_by_source_path=notes)


# ---------------------------------------------------------------------------------------
# Markup preprocessing
#
# EA's raw markup is a different convention from every other corpus the pipeline handles:
# most annotation tags are self-closing and either wrap zero or exactly one following word
# (e.g. "<AmE/>gotten", "<?/>pulled", standalone "<O/>"), rather than the explicit
# open+close spans ("<-> word </->") the shared dispatch engine (rules/family_dispatch.py
# and friends) expects. Rather than teach that shared, already-verified engine a new
# "wraps the next token" mode, each row's text is rewritten here into the *equivalent,
# already-recognized* open+close spellings before it ever reaches the shared tokenizer, so
# no changes are needed to uncertainty.py / untranscribed.py / repair_normalization.py /
# foreign.py at all -- only two small additions to family_dispatch.py's structural tag
# tables (for the sociolinguistic-register tags and <quote_>, which have no equivalent
# already-recognized spelling to reuse).
#
# Mapping (verified against real occurrences in iceea_raw.txt):
#   <?/>word                          -> "<?>word</?>"            (uncertainty.py)
#   <*/>word (rare "uncertain" variant, always attached, verified) -> same as <?/>
#   <./>word, rare <.>word, standalone <-/>word (no open <-_> span active),
#   <-_>...<-/> span, <-/word> (written-text variant, word embedded in the close tag)
#                                      -> "<.>...</.>"             (repair_normalization.py)
#   <-_word><+_word>  (word embedded in the tag, no wrapped span) -> "<->word</-><+>word</+>"
#   <O_>...<O/> span, standalone <O/> (always empty)  -> "<O>...</O>"  (untranscribed.py)
#   <ea_>...<ea/> span, standalone <ea/>word           -> "<indig>...</indig>" (foreign.py)
#   <foreign_>...<foreign/> span, standalone <foreign/>word, <fr/>word (French, verified)
#                                      -> "<foreign=EA-Foreign>...</foreign=EA-Foreign>"
#   <AmE/>word, <slang/>word, <afr/>word, <onom/>word -> synthetic <ea-reg:*> pairs, new
#                                      family_dispatch.py entries -> <hi rend="...">
#   <name/>, <names/>, <number/>, <title/> (anonymization placeholders, always empty)
#                                      -> "<@></@>"                (existing pseudonym mapping)
#   <quote_>, <quote/>                -> passed through unchanged (new/existing
#                                         family_dispatch.py STRUCTURAL_*_TARGETS entries)
#   <Ea/> (capitalized) -> alias of <ea/>. Anything not recognized here (a handful of
#   one-off corrupted/malformed markers, e.g. transposed "<-+word>") is left completely
#   unchanged and falls through to the shared engine's existing default handling for an
#   unrecognized tag (kept as literal text) -- safer than guessing at a one-off typo.
TAG_RE = re.compile(r"<[^<>\n]+>")
WORD_RE = re.compile(r"[^\s<]+")
# A handful of rows have a genuinely malformed speaker marker with no closing ">" at all
# (verified: two rows in S1B022K truncate mid-tag at the very end of the row; one row in
# S1B050T is missing the ">" for a mid-utterance speaker change). Since a speaker marker
# carries no transcript content even when well-formed (SPEAKER_RE-recognized ones are
# simply dropped by family_dispatch.py), dropping a malformed one loses nothing a
# well-formed one would have kept -- safer than leaving an unrecognized "<$..." fragment
# to leak into the output as literal text.
UNCLOSED_SPEAKER_MARKER_RE = re.compile(r"<\$[A-Za-z][A-Za-z0-9?]*(?![^<]*>)")
# S2B028T only occurrence: "Berta <?/Koda argues" -- the uncertain-word marker's closing
# ">" is simply missing (the tag runs straight into the word it wraps). Insert it back.
UNCLOSED_UNCERTAIN_MARKER_RE = re.compile(r"(<\?/[A-Za-z][A-Za-z']*)(?!>)")
# W1A010T, 5 occurrences: a "<-_word><+_word>" correction pair where the first tag's own
# closing ">" is missing -- sometimes replaced by one extra stray "<" (e.g.
# "<-_pollition<<+_pollution>"), sometimes just absent (e.g. "<-_lead<+_leads>"). Either
# way, inserting the missing ">" (and dropping any extra stray "<") recovers a well-formed
# pair that the normal per-tag handling below already knows how to process independently.
MISSING_CORRECTION_CLOSE_RE = re.compile(r"(<-_[^<>]+)<+(?=\+_)")

INCOMPLETE_OPEN = "<.>"
INCOMPLETE_CLOSE = "</.>"

# Hybrid families: have both a real open-span form ("<x_>") and a close form ("<x/>") in
# the source, where a close with no matching open currently active means "wrap just the
# next adjacent word" instead of "close a span". Keyed by the bare family name (lowercased,
# no leading/trailing "_" or "/"). "french"/"latin" (W2E011T/W2A012T, each verified: real
# French/Latin phrases) and "afr" (W2B010T verified: a multi-word Xhosa/Zulu song title,
# "<afr_>Pata Pata<afr/>" -- a genuine span, alongside afr's far more common single-word
# register use below) all route through the same machinery as "foreign"/"ea".
HYBRID_OPEN_ALIASES = {"ea": "ea", "o": "o", "foreign": "foreign", "french": "foreign", "latin": "foreign", "afr": "afr"}
HYBRID_CLOSE_ALIASES = {
    "ea": "ea", "o": "o", "foreign": "foreign", "fr": "foreign", "french": "foreign", "latin": "foreign", "afr": "afr",
}
HYBRID_TARGETS = {
    "ea": ("<indig>", "</indig>"),
    "o": ("<O>", "<O/>"),
    "foreign": ("<foreign=EA-Foreign>", "</foreign=EA-Foreign>"),
    "afr": ("<ea-reg:afr>", "</ea-reg:afr>"),
}
# Bare family name with no trailing "_"/"/" at all (a missing-slash typo, verified in
# context: S1B009K "<AmE>gotten", S2B028T "<ea><O/>") -- treat identically to the normal
# close/self-closing spelling.
BARE_FAMILY_ALIASES = {"ea", "ame"}

# Word-only families: always self-closing in the source, never have a real open form.
WORD_ONLY_ALIASES = {"?": "?", "*": "?", "ame": "ame", "slang": "slang", "onom": "onom"}
WORD_ONLY_TARGETS = {
    "?": ("<?>", "</?>"),
    "ame": ("<ea-reg:AmE>", "</ea-reg:AmE>"),
    "slang": ("<ea-reg:slang>", "</ea-reg:slang>"),
    "onom": ("<ea-reg:onom>", "</ea-reg:onom>"),
}

PLACEHOLDER_FAMILIES = {"name", "names", "number", "title"}

# Bare bracketed words with no recognized family marker at all, individually verified
# against their raw context. UNWRAP_TO_TEXT are genuine transcribed words/interjections
# (S1B025K "<Huh>"/"<Uha>", S1B008T "<eh>", S1B032T "<Hmm>", W1A010T "use<used>"/
# "<-_overeat><overate>", W2A004T "<orth>secretariat", W2B023T "<mackerels>") -- keeping
# the word but dropping the stray brackets is more faithful than either fabricating
# structure or leaving raw markup visible. SILENT_DROP are annotator
# comments/labels about the surrounding speech rather than words anyone said (S2B044T "up
# to now <idiom> we", S1B050T "tell <lexeme> as", W2B024T "new drug called,\" <punct>
# Azithromycin") -- keeping them as literal text would fabricate that the speaker said
# "idiom"/"lexeme"/"punct", so they're dropped instead.
UNWRAP_TO_TEXT = {"huh", "uha", "hmm", "eh", "used", "overate", "orth", "mackerels"}
SILENT_DROP = {"idiom", "lexeme", "punct"}


def preprocess_ea_markup(text: str) -> str:
    text = UNCLOSED_SPEAKER_MARKER_RE.sub("", text)
    text = UNCLOSED_UNCERTAIN_MARKER_RE.sub(r"\1>", text)
    text = MISSING_CORRECTION_CLOSE_RE.sub(r"\1><", text)
    hybrid_open = {family: False for family in HYBRID_TARGETS}
    incomplete_open = False
    out: list[str] = []
    pos = 0
    for match in TAG_RE.finditer(text):
        out.append(text[pos:match.start()])
        tag = match.group(0)
        pos = match.end()
        inner = tag[1:-1]
        lowered = inner.lower()
        if lowered in BARE_FAMILY_ALIASES:
            lowered = lowered + "/"

        if inner.startswith("$"):
            out.append(tag)  # speaker marker -- untouched, already handled by SPEAKER_RE
            continue
        if lowered == "#/":
            # S1B050K:0:112:A only occurrence: "<$A> <#/>Now Angela Mambo..." -- doesn't
            # match this codebase's recognized source-boundary anchor forms ("<#>" /
            # "<#N:M>"), and carries no transcript content of its own either way; drop it
            # rather than let an unrecognized "<#...>" leak into the output as literal text.
            continue
        if lowered in UNWRAP_TO_TEXT:
            out.append(inner)
            continue
        if lowered in SILENT_DROP:
            continue

        # -- incomplete/disfluency family ("-" and "." both target the same output) --
        if lowered in ("-_", "."):
            incomplete_open = True
            out.append(INCOMPLETE_OPEN)
            continue
        if lowered in ("-/", "./", " /"):
            if incomplete_open:
                incomplete_open = False
                out.append(INCOMPLETE_CLOSE)
            else:
                word, pos = _consume_adjacent_word(text, pos)
                out.append(INCOMPLETE_OPEN + word + INCOMPLETE_CLOSE)
            continue
        if lowered.startswith("-_") and lowered != "-_":
            out.append(f"<->{inner[2:]}</->")
            continue
        if lowered.startswith("+_"):
            out.append(f"<+>{inner[2:]}</+>")
            continue
        if lowered.startswith("-/") and lowered != "-/":
            # Written-text variant: the reformulated/repeated word is embedded directly in
            # the close tag rather than following as separate plain text (e.g.
            # "<-/performence>"). Same "incomplete" family, word given inline instead.
            out.append(INCOMPLETE_OPEN + inner[2:] + INCOMPLETE_CLOSE)
            continue
        if lowered.startswith("_") and len(lowered) > 1:
            # W1A010T only occurrence: "<_lead>" -- missing the leading "-" of "<-_lead>".
            out.append(f"<->{inner[1:]}</->")
            continue
        if lowered.startswith("+-") and len(lowered) > 2:
            # W1A010T, 2 occurrences: "<+-leads>"/"<+-areas>" -- "+" and "-"/"_" transposed
            # in what's otherwise a normal "<+_word>" insertion marker.
            out.append(f"<+>{inner[2:]}</+>")
            continue
        if lowered.startswith("-+") and len(lowered) > 2:
            # S1B023K (4x "<-_problem><-+problems>") and W1A001T (1x "<-_of><-+_in>"): the same
            # insertion marker with "+" and "-" transposed the other way round.
            out.append(f"<+>{inner[2:].lstrip('_')}</+>")
            continue
        if lowered.startswith("/") and len(lowered) > 1:
            # W2F019T only occurrence: "</hestiated>" -- missing the leading "-" of
            # "<-/hestiated>". Same "incomplete" family as the "-/word" form above.
            out.append(INCOMPLETE_OPEN + inner[1:] + INCOMPLETE_CLOSE)
            continue

        # -- placeholder families: always-empty anonymization markers --
        if lowered.rstrip("/") in PLACEHOLDER_FAMILIES:
            out.append("<@></@>")
            continue

        # -- hybrid families: ea (indigenous), o (untranscribed), foreign --
        if lowered.endswith("_") and lowered[:-1] in HYBRID_OPEN_ALIASES:
            family = HYBRID_OPEN_ALIASES[lowered[:-1]]
            hybrid_open[family] = True
            out.append(HYBRID_TARGETS[family][0])
            continue
        if lowered.endswith("/") and lowered[:-1] in HYBRID_CLOSE_ALIASES:
            family = HYBRID_CLOSE_ALIASES[lowered[:-1]]
            open_target, close_target = HYBRID_TARGETS[family]
            if hybrid_open[family]:
                hybrid_open[family] = False
                out.append(close_target)
            else:
                word, pos = _consume_adjacent_word(text, pos)
                out.append(open_target + word + close_target)
            continue

        # -- word-only families: AmE/slang/afr/onom register tags, ?/* uncertainty --
        if lowered.endswith("/") and lowered[:-1] in WORD_ONLY_ALIASES:
            family = WORD_ONLY_ALIASES[lowered[:-1]]
            open_target, close_target = WORD_ONLY_TARGETS[family]
            word, pos = _consume_adjacent_word(text, pos)
            out.append(open_target + word + close_target)
            continue

        # Not recognized (includes <quote_>/<quote/>, already handled by
        # family_dispatch.py directly, plus any one-off corrupted/malformed marker) --
        # pass through unchanged.
        out.append(tag)
    out.append(text[pos:])
    return "".join(out)


def _consume_adjacent_word(text: str, pos: int) -> tuple[str, int]:
    """If a real word starts immediately at `pos` (no whitespace/tag gap), consume and
    return it plus the advanced position; otherwise there is nothing to wrap (a genuinely
    standalone marker) and pos is returned unchanged."""
    if pos >= len(text) or text[pos].isspace() or text[pos] == "<":
        return "", pos
    match = WORD_RE.match(text, pos)
    assert match is not None
    return match.group(0), match.end()
