from __future__ import annotations

import re

from lxml import etree

from shared.models import ExtractedTextSource, SourceFileRecord, SourceParagraph


# ---------------------------------------------------------------------------------------
# Spoken: DATA/ICE-corpus/ICE_NIG_Originals/spoken/<genre>/<file>.txt
#
# Plain-text turn-based transcripts, one line per turn: "Transcription <N>   <utterance
# text>". N is a per-speaker turn label local to the file (not a stable id reused across
# files) -- dropped entirely here, the same way ICE's own inline "<$A>"/"<$B>" speaker
# markers are simply dropped everywhere else in this pipeline. One raw-source typo
# verified (missing the "s": "Trancription", in
# .../spoken/business transactions/btr_05.txt, 29 of 608 lines) -- tolerated directly in
# the regex rather than special-cased.
#
# Roughly half the files (the monologic genres -- broadcast news/talks, unscripted
# speeches, demonstrations, class lessons, and some commentaries) have no turn markers at
# all: just one continuous, unsegmented transcript with no internal punctuation or
# boundary markers either. Kept as a single paragraph (and so a single sentence, absent
# any recognized source boundary marker) -- the same fallback already used for East
# Africa's unsegmented written texts (see extractors/ea.py's single-row files).
TURN_RE = re.compile(r"^Trans?cription\s+\d+\s*(.*)$")


def extract_nig_spoken_record(record: SourceFileRecord) -> list[ExtractedTextSource]:
    lines = [line.strip() for line in record.raw_text.splitlines() if line.strip()]
    if not any(TURN_RE.match(line) for line in lines):
        paragraphs = [record.raw_text.strip()] if record.raw_text.strip() else []
    else:
        paragraphs = []
        for line in lines:
            match = TURN_RE.match(line)
            paragraphs.append(match.group(1).strip() if match else line)
    return [
        ExtractedTextSource(
            source_path=record.source_path,
            canonical_file_id=record.canonical_file_id,
            part_key="1",
            raw_paragraphs=paragraphs,
        )
    ]


# ---------------------------------------------------------------------------------------
# Written: DATA/ICE-corpus/ICE_NIG_Originals/written/<genre>/<file>.xml
#
# Real (if occasionally irregularly encoded -- ASCII/UTF-8/extended-ASCII all occur, see
# run_pipeline.py's directory walk) XML in a bespoke, non-ICE, non-TEI schema:
# <annotated><meta>...</meta><text><heading>...</heading><p>...</p>...</text></annotated>.
# <meta> (transcriber/date/place/author demographics) is ignored entirely, matching every
# other corpus's minimal teiHeader (no per-corpus demographic fields anywhere else in this
# pipeline). Confirmed via a full lxml tag survey (every one of the 510 source files
# parses cleanly with recover=True) that <text>'s only direct children are <heading> and
# <p>, and that the tag vocabulary below is exhaustive -- an unrecognized tag raises
# rather than silently leaking raw markup into the output.
#
# Each <heading>/<p> becomes its own raw_paragraph; inline elements inside them are
# rewritten here into the shared cleaning engine's already-recognized pseudo-tag
# spellings (the same technique extractors/ea.py uses for East Africa), so no changes are
# needed to rules/family_dispatch.py or the families/* modules at all -- every tag this
# corpus uses maps onto a spelling those already recognize:
#   heading                              -> <h>...</h>                       (head)
#   italics/boldface/underline/superscript/subscript
#                                         -> <it>/<bold>/<ul>/<sp>/<sb>       (hi rend=...)
#   mention, footnote                    -> unchanged (already recognized spellings) (q, note)
#   quote                                -> <quote_>...<quote/>              (quote)
#   editor-comment (wraps text)          -> <&>...</&>                       (editorialcomment)
#   editor-comment (self-closing/empty)  -> dropped
#   deleted (wraps text)                 -> <delete>...</delete>             (del)
#   deleted (self-closing/empty)         -> dropped
#   error corrected="X" (non-empty)      -> <->original</-><+>X</+>          (normative del+ins)
#   error superfluous="yes", or no
#     "corrected"/"superfluous" attr at all (28 verified stray-punctuation cases)
#                                         -> <->original</->                 (normative del, no reg)
#   indigenous                           -> <indig>...</indig>               (foreign, und)
#   other-language language="X"          -> <foreign=X>...</foreign=X>      (foreign, X or und)
#   other-language (no language attr)    -> <foreign=unknown>...</foreign=unknown>
#   x-anonym-x (always self-closing)     -> <@></@>                         (supplied, empty)
#   unclear characters="1"/words="1"     -> <unclear-character>/<unclear-word>
#   unclear other counts (incl. "?"), or no attrs at all -> <unclear-words> (safe default)
#   object type="X" (or bare)            -> <O>{X or "object"}</O>          (untranscribed --
#                                            content-classified into gap/figure/table by the
#                                            existing families/tei_retarget.py logic)
#   signature (self-closing)             -> <O>signature</O>
#   punctuation, coll, typeface-change, discontinuous
#                                         -> unwrapped to their own text content only (no
#                                            existing TEI equivalent for these annotation
#                                            types; each is individually rare/one-off)
#   break (self-closing)                 -> dropped entirely (no content to preserve)
#   dot (self-closing)                   -> literal "."
#   hyphen (self-closing)                -> literal "-"
LANGUAGE_TOKEN_RE = re.compile(r"[^A-Za-z0-9_-]")


def extract_nig_written_record(record: SourceFileRecord) -> list[ExtractedTextSource]:
    tree = etree.fromstring(record.raw_text.encode("utf-8"), parser=etree.XMLParser(recover=True))
    paragraphs: list[str] = []
    if tree is not None:
        for text_el in tree.findall(".//text"):
            for child in text_el:
                if child.tag == "heading":
                    content = _strip_decorative_anonym_brackets(_serialize_children(child).strip())
                    if content:
                        paragraphs.append(f"<h>{content}</h>")
                elif child.tag == "p":
                    content = _strip_decorative_anonym_brackets(_serialize_children(child).strip())
                    if content:
                        paragraphs.append(SourceParagraph(content))
    return [
        ExtractedTextSource(
            source_path=record.source_path,
            canonical_file_id=record.canonical_file_id,
            part_key="1",
            raw_paragraphs=paragraphs,
            has_sentence_markup=False,
        )
    ]


# A handful of x-anonym-x placeholders (verified: 2 files, social_letters/sl_25.xml and
# sl_26.xml/sl_28.xml) are additionally wrapped by the original annotator in literal
# "<...>" angle brackets as a human-readable "this is an anonymized name" convention --
# properly escaped in the source as "&lt;"/"&gt;" around the <x-anonym-x/> element (and
# sometimes around each of two adjacent placeholders making up a full name, with
# inconsistent whitespace). The placeholder itself already carries that meaning via its
# own <@></@> markup, so these decorative brackets are redundant and, left in, leak as
# bare "<"/">" characters into the cleaned text. Stripped here rather than routed through
# the shared engine, since after entity-decoding they're just punctuation, not a tag.
BRACKET_BEFORE_ANONYM_RE = re.compile(r"<\s*(?=<@></@>)")
BRACKET_AFTER_ANONYM_RE = re.compile(r"(?<=<@></@>)\s*>")


def _strip_decorative_anonym_brackets(text: str) -> str:
    text = BRACKET_BEFORE_ANONYM_RE.sub("", text)
    text = BRACKET_AFTER_ANONYM_RE.sub("", text)
    return text


def _serialize_children(element: etree._Element) -> str:
    parts = [element.text or ""]
    for child in element:
        parts.append(_serialize_element(child))
        parts.append(child.tail or "")
    return "".join(parts)


def _serialize_element(el: etree._Element) -> str:
    tag = el.tag
    inner = _serialize_children(el)
    if tag == "italics":
        return f"<it>{inner}</it>"
    if tag == "boldface":
        return f"<bold>{inner}</bold>"
    if tag == "underline":
        return f"<ul>{inner}</ul>"
    if tag == "superscript":
        return f"<sp>{inner}</sp>"
    if tag == "subscript":
        return f"<sb>{inner}</sb>"
    if tag == "mention":
        return f"<mention>{inner}</mention>"
    if tag == "footnote":
        return f"<footnote>{inner}</footnote>"
    if tag == "quote":
        return f"<quote_>{inner}<quote/>"
    if tag == "editor-comment":
        return f"<&>{inner}</&>" if inner.strip() else ""
    if tag == "deleted":
        return f"<delete>{inner}</delete>" if inner.strip() else ""
    if tag == "error":
        corrected = (el.get("corrected") or "").strip()
        if corrected:
            return f"<->{inner}</-><+>{corrected}</+>"
        return f"<->{inner}</->"
    if tag == "indigenous":
        return f"<indig>{inner}</indig>"
    if tag == "other-language":
        language = LANGUAGE_TOKEN_RE.sub("-", (el.get("language") or "unknown").strip() or "unknown")
        return f"<foreign={language}>{inner}</foreign={language}>"
    if tag == "x-anonym-x":
        return "<@></@>"
    if tag == "unclear":
        return _unclear_marker(el)
    if tag == "object":
        kind = (el.get("type") or "object").strip() or "object"
        return f"<O>{kind}</O>"
    if tag == "signature":
        return "<O>signature</O>"
    if tag in {"punctuation", "coll", "typeface-change", "discontinuous"}:
        return inner
    if tag == "break":
        return ""
    if tag == "dot":
        return "."
    if tag == "hyphen":
        return "-"
    raise ValueError(f"unrecognized ICE_NIG written tag: <{tag}>")


def _unclear_marker(el: etree._Element) -> str:
    words = (el.get("words") or "").strip()
    if words == "1":
        return "<unclear-word>"
    if words and words != "?":
        return "<unclear-words>"
    characters = (el.get("characters") or "").strip()
    if characters == "1":
        return "<unclear-character>"
    if characters and characters != "?":
        return "<unclear-characters>"
    return "<unclear-words>"
