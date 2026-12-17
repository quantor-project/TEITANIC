from __future__ import annotations

import re

from families.entities import normalize_node_attrs, normalize_text_payload, sanitize_attribute_payload
from families.tei_retarget import retarget_children
from rules.family_dispatch import dispatch_label
from rules.load_rule_schema import RuleSchema
from shared.id_policy import make_text_id
from shared.models import SPEAKER_FAMILY, Action, CleanNode, CorpusBuildResult, ExtractedTextSource, PendingSpan, PreparedParagraph, PreparedText, SentenceBoundary, SourceParagraph
from shared.source_boundaries import boundary_family, is_source_boundary_token
from shared.source_corrections import SourceCorrectionTracker, apply_source_corrections
from shared.symbol_descriptions import replace_symbol_descriptions, restore_symbol_placeholders


TOKEN_RE = re.compile(r"(<[^<>\n]+>|&(#[0-9]+|#x[0-9A-Fa-f]+|[A-Za-z][A-Za-z0-9_.:-]*);?)")
PLACEHOLDER_RE = re.compile(r"\uFFF0(\d+)\uFFF1")
EXTRA_CORPUS_TAG_RE = re.compile(r"<X>|</X>|</x>")
INVALID_XML_RE = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F-\x9F]")
SPEAKER_MARKER_FRAGMENT_RE = re.compile(r"<\$\s*[A-Za-z][A-Za-z0-9?]*(?=\s*(?:<|$))")
SINGLE_CONTEXT_ENTITY_CORRECTION_SOURCE = "Mille i&icircumflexle bridge"
SINGLE_CONTEXT_ENTITY_CORRECTION_TARGET = "Mille \u00eeles bridge"

# Short unclosed <&> comments (20 words or fewer) whose output was checked: the comment
# really runs to the end of its paragraph, so a note up to there is right. Keyed by
# (canonical file id, comment text as logged).
REVIEWED_SHORT_UNCLOSED_EDITORIAL: set[tuple[str, str]] = {
    ("s1b019", "students ' laughter"),  # HK: "We all are <&> students ' laughter"
    ("s1a075", "laughs"),  # HK: "... the answer to your question <&> laughs"
    ("w1b029", "round Rubber stamp of Allahabad Bank"),  # India: end of the letter
    ("s1a066", "laughter"),  # Ireland: "<#> No <&> laughter"
    ("s2a054", "counting"),  # Ireland: "<#> <&> counting"
}


def tracker_file_id(tracker: SourceCorrectionTracker | None) -> str:
    return tracker.current_canonical_file_id.lower() if tracker is not None else ""


def build_corpus(
    text_sources: list[ExtractedTextSource],
    source_files_processed: int,
    corpus_prefix: str,
    schema: RuleSchema,
    channel: str,
    source_correction_tracker: SourceCorrectionTracker | None = None,
) -> CorpusBuildResult:
    # Every subtext (an extractor part_key: the <I>...</I> block / anchor subtext number)
    # becomes its own output text/file. Units that an extractor split out of the same
    # subtext (e.g. spoken utterance groups, GB master-file segments, or anchor-less text
    # attached to the preceding part) are concatenated back together in source order.
    order: list[tuple[str, str]] = []
    grouped: dict[tuple[str, str], list[ExtractedTextSource]] = {}
    for source in text_sources:
        key = (source.canonical_file_id, source.part_key)
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(source)

    texts: list[PreparedText] = []
    paragraphs_kept = 0
    paragraphs_pruned = 0
    for canonical_file_id, part_key in order:
        parts = grouped[(canonical_file_id, part_key)]
        paragraphs: list[PreparedParagraph] = []
        raw_items = [
            (source, raw, source.speakers[index] if index < len(source.speakers) else "")
            for source in parts
            for index, raw in enumerate(source.raw_paragraphs)
        ]
        extra_corpus_carry = extra_corpus_carry_flags([raw for _, raw, _ in raw_items])
        for (source, raw_paragraph, speaker), starts_in_extra_corpus in zip(raw_items, extra_corpus_carry):
            if source_correction_tracker is not None:
                source_correction_tracker.set_context(source.source_path, source.canonical_file_id)
            cleaned = clean_paragraph(raw_paragraph, schema, source_correction_tracker, starts_in_extra_corpus)
            if cleaned is None:
                paragraphs_pruned += 1
                continue
            children = retarget_children(cleaned.children, channel)
            if speaker:
                # Marks the speaker for the writer, which adds it to the ids of this
                # unit's <s>. Not a sentence break: the unit starts a new <s> anyway.
                children = [SentenceBoundary(family=SPEAKER_FAMILY, speaker=speaker), *children]
            cleaned = PreparedParagraph(
                children=children,
                in_source_paragraph=isinstance(raw_paragraph, SourceParagraph),
            )
            paragraphs.append(cleaned)
            if is_anchor_only(cleaned):
                paragraphs_pruned += 1
            else:
                paragraphs_kept += 1
        if all(is_anchor_only(paragraph) for paragraph in paragraphs):
            continue
        texts.append(
            PreparedText(
                # Non-numeric part keys (Ireland written's "fallback") only occur on
                # single-subtext files, so they take subtext index 1.
                text_id=make_text_id(corpus_prefix, canonical_file_id, int(part_key) if part_key.isdigit() else 1),
                source_path=parts[0].source_path,
                canonical_file_id=canonical_file_id,
                source_part=part_key,
                paragraphs=paragraphs,
                has_sentence_markup=parts[0].has_sentence_markup,
            )
        )
    return CorpusBuildResult(
        texts=texts,
        source_files_processed=source_files_processed,
        texts_generated=len(texts),
        paragraphs_kept=paragraphs_kept,
        paragraphs_pruned=paragraphs_pruned,
    )


def is_anchor_only(paragraph: PreparedParagraph) -> bool:
    return all(isinstance(child, SentenceBoundary) for child in paragraph.children)


def extra_corpus_carry_flags(raw_paragraphs: list[str]) -> list[bool]:
    """For each raw paragraph, whether it starts inside an <X>...</X> extra-corpus span
    opened in an earlier paragraph. Spans are otherwise tracked per paragraph, so an <X>
    whose </X> only arrives in a later paragraph (common in spoken files, where each
    utterance is its own paragraph) would leave everything after the first paragraph
    unmarked. A span is only carried forward when a matching </X> actually follows; an
    <X> that is never closed stays confined to its own paragraph."""
    tags_per_paragraph = [EXTRA_CORPUS_TAG_RE.findall(raw) for raw in raw_paragraphs]
    flags = [False] * len(raw_paragraphs)
    for index, tags in enumerate(tags_per_paragraph):
        if not tags or tags[-1] != "<X>":
            continue
        # Find the next paragraph that mentions <X>/</X> at all; carry only if it closes.
        for later in range(index + 1, len(raw_paragraphs)):
            later_tags = tags_per_paragraph[later]
            if not later_tags:
                continue
            if later_tags[0] != "<X>":
                for carried in range(index + 1, later + 1):
                    flags[carried] = True
            break
    return flags


def clean_paragraph(
    raw_text: str,
    schema: RuleSchema,
    source_correction_tracker: SourceCorrectionTracker | None = None,
    starts_in_extra_corpus: bool = False,
) -> PreparedParagraph | None:
    segments: list[str | CleanNode | SentenceBoundary] = []
    stack: list[PendingSpan] = []
    if starts_in_extra_corpus:
        apply_action(dispatch_label("<X>", schema), stack, segments, schema)
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    text = apply_source_corrections(text, source_correction_tracker)
    text = replace_symbol_descriptions(text, source_correction_tracker)
    text = apply_single_context_entity_correction(text, source_correction_tracker)
    text = strip_invalid_xml_chars(text)
    text = remove_speaker_marker_fragments(text, source_correction_tracker)
    last = 0
    for match in TOKEN_RE.finditer(text):
        if match.start() > last:
            append_item(text[last:match.start()].replace("\n", " "), stack, segments)
        token = match.group(0)
        if is_source_boundary_token(token):
            append_boundary_marker(token, stack, segments, schema, source_correction_tracker, text, match.start(), match.end())
        else:
            dispatched = dispatch_label(token, schema)
            for action in (dispatched if isinstance(dispatched, list) else [dispatched]):
                apply_action(action, stack, segments, schema)
        last = match.end()
    if last < len(text):
        append_item(text[last:].replace("\n", " "), stack, segments)
    while stack:
        finalize_unclosed_span(stack.pop(), stack, segments, schema, source_correction_tracker, text)
    normalized = normalize_chunks(segments, schema)
    if not normalized:
        return None
    plain_text = collapse_whitespace("".join(chunk for chunk in flatten_chunks(normalized)))
    has_nodes = any(isinstance(chunk, CleanNode) for chunk in normalized)
    if not plain_text and not has_nodes:
        # A paragraph that is only a unit anchor ("<ICE-CAN:W2A-034#61:1>" on its own
        # line, its <h> following as the next paragraph) keeps the anchor, so the writer
        # knows the heading starts its own unit. It writes nothing itself.
        boundaries = [chunk for chunk in normalized if isinstance(chunk, SentenceBoundary)]
        return PreparedParagraph(children=boundaries) if boundaries else None
    return PreparedParagraph(children=normalized)


def remove_speaker_marker_fragments(text: str, tracker: SourceCorrectionTracker | None = None) -> str:
    def replace(match: re.Match[str]) -> str:
        if tracker is not None:
            tracker.record_output_transformation(
                rule_name="residual_cleanup:speaker_marker_fragment",
                before_text=text,
                start=match.start(),
                end=match.end(),
                interpreted_correction="remove source speaker marker fragment from output text",
                output_impact="source speaker metadata omitted from generated XML text",
                confidence="high",
            )
        return " "

    return SPEAKER_MARKER_FRAGMENT_RE.sub(replace, text)


def apply_single_context_entity_correction(text: str, tracker: SourceCorrectionTracker | None = None) -> str:
    if SINGLE_CONTEXT_ENTITY_CORRECTION_SOURCE not in text:
        return text
    if tracker is None:
        return text
    source_path = tracker.current_source_path.replace("\\", "/")
    if tracker.current_canonical_file_id != "s2b006":
        return text
    if "/ICE_CAN_Originals/S2B-006.TXT" not in source_path:
        return text
    return text.replace(
        SINGLE_CONTEXT_ENTITY_CORRECTION_SOURCE,
        SINGLE_CONTEXT_ENTITY_CORRECTION_TARGET,
        1,
    )


def apply_action(
    action: Action,
    stack: list[PendingSpan],
    segments: list[str | CleanNode | SentenceBoundary],
    schema: RuleSchema,
) -> None:
    if action.kind == "skip":
        return
    if action.kind == "text":
        append_item(action.text or "", stack, segments)
        return
    if action.kind == "self":
        append_item(CleanNode(tag=action.tag or "pending", attrs=dict(action.attrs), children=[]), stack, segments)
        return
    if action.kind == "open":
        stack.append(
            PendingSpan(
                tag=action.tag or "pending",
                mode=action.mode or "node_children",
                attrs=dict(action.attrs),
                attr_name=action.attr_name,
                default_payload=action.default_payload,
            )
        )
        return
    if action.kind == "close":
        if action.tag is None:
            close_top_of_stack(stack, segments, schema)
        else:
            close_span(action.tag, stack, segments, schema)


def close_span(tag: str, stack: list[PendingSpan], segments: list[str | CleanNode | SentenceBoundary], schema: RuleSchema) -> None:
    for index in range(len(stack) - 1, -1, -1):
        if stack[index].tag != tag:
            continue
        if tag == "surplus" and index != len(stack) - 1:
            # </X> with spans still open inside it (typically a transcriber's unclosed
            # <&> editorial comment): force-closing them here would bypass the
            # unclosed-span handling in finalize_unclosed_span. Leave the <surplus>
            # open instead; it is closed at paragraph end along with its inner spans.
            return
        while len(stack) - 1 > index:
            finalize_span(stack.pop(), stack, segments, schema)
        finalize_span(stack.pop(), stack, segments, schema)
        return


def close_top_of_stack(stack: list[PendingSpan], segments: list[str | CleanNode | SentenceBoundary], schema: RuleSchema) -> None:
    # Wildcard close for the raw "</>" marker: closes whatever span is currently open,
    # regardless of its tag name, instead of searching for a specific tag match.
    if not stack:
        return
    finalize_span(stack.pop(), stack, segments, schema)


def append_boundary_marker(
    token: str,
    stack: list[PendingSpan],
    segments: list[str | CleanNode | SentenceBoundary],
    schema: RuleSchema,
    source_correction_tracker: SourceCorrectionTracker | None,
    source_text: str,
    start: int,
    end: int,
) -> None:
    while stack and stack[-1].mode == "node_attr":
        span = stack.pop()
        if source_correction_tracker is not None:
            source_correction_tracker.record_manual_review(
                rule_name=f"boundary_interaction:forced_{span.tag}_close_before_boundary",
                before_text=source_text,
                start=start,
                end=end,
                interpreted_correction=f"close unclosed <{span.tag}> before {token}",
                confidence="medium",
                reviewer_status="manual_review_required",
            )
        finalize_span(span, stack, segments, schema)
    append_item(SentenceBoundary(family=boundary_family(token), raw_marker=token), stack, segments)


def finalize_unclosed_span(
    span: PendingSpan,
    stack: list[PendingSpan],
    segments: list[str | CleanNode | SentenceBoundary],
    schema: RuleSchema,
    source_correction_tracker: SourceCorrectionTracker | None,
    source_text: str,
) -> None:
    if span.tag == "editorialcomment" and span.mode == "node_children":
        payload = collapse_whitespace(flatten_plain_text(span.chunks))
        has_boundary = chunks_contain_sentence_boundary(span.chunks)
        # Over 20 words or a sentence break: not a comment that runs on to the paragraph end
        # but text the <&> was wrongly left open over (e.g. HK S1A-035 speech), so the words
        # stay as ordinary text. (A per-file list that kept four such spans as notes was
        # removed on 2026-12-08: its folder names had not matched since 2026-09-03, and
        # with editorial notes left out of the word count it would have dropped speech.)
        keep_as_text = has_boundary or count_words(payload) > 20
        if not payload:
            # A bare "<&>" at the paragraph end, mostly ICE-India written, where the closer
            # comes paragraphs later ("by KALPANA RAJARAM <&>" ... "</p> </&>"): nothing is
            # lost here, and the later paragraphs are ordinary text.
            status = ("resolved_nothing_inside", False)
        elif keep_as_text:
            status = ("resolved_kept_as_text", False)
        elif (tracker_file_id(source_correction_tracker), payload) in REVIEWED_SHORT_UNCLOSED_EDITORIAL:
            status = ("reviewed_note_to_paragraph_end", False)
        else:
            status = ("manual_review_required", True)
        if source_correction_tracker is not None:
            source_correction_tracker.record_manual_review(
                rule_name="manual_review:unclosed_editorialcomment_span",
                before_text=source_text,
                start=0,
                end=min(len(source_text), 120),
                interpreted_correction=f"unclosed <&> closed at paragraph end; content: {payload[:80]!r}",
                confidence="low" if status[1] else "high",
                reviewer_status=status[0],
                manual_review_required=status[1],
            )
        if keep_as_text:
            if payload:
                append_item(payload, stack, segments)
            return
    finalize_span(span, stack, segments, schema)


def finalize_span(span: PendingSpan, stack: list[PendingSpan], segments: list[str | CleanNode | SentenceBoundary], schema: RuleSchema) -> None:
    payload = flatten_plain_text(span.chunks)
    if span.mode == "drop":
        return
    if span.mode == "plain":
        text_value = collapse_whitespace(normalize_text_payload(payload, schema.entity_map))
        if text_value:
            append_item(text_value, stack, segments)
        return
    if span.mode == "node_attr":
        attrs = dict(span.attrs)
        attr_name = span.attr_name or "text"
        attr_source = payload if collapse_whitespace(payload) else (span.default_payload or "")
        attr_value = sanitize_attribute_payload(attr_source, schema.entity_map)
        if attr_value:
            attrs[attr_name] = attr_value
        if not attrs:
            return
        append_item(CleanNode(tag=span.tag, attrs=attrs, children=[]), stack, segments)
        return
    if not span.chunks and span.default_payload:
        children = normalize_chunks([span.default_payload], schema)
    else:
        children = normalize_chunks(span.chunks, schema)
    if not children and span.tag == "surplus":
        # An <X> with nothing after it in this paragraph (its content, if any, follows
        # in the next paragraph via extra_corpus_carry_flags) -- not worth a marker.
        return
    if not children and not span.attrs and span.tag not in {"hi", "note", "editorialcomment", "unclear", "uncertain", "untranscribed", "head", "supplied"}:
        return
    append_item(CleanNode(tag=span.tag, attrs=dict(span.attrs), children=children), stack, segments)


def append_item(item: str | CleanNode | SentenceBoundary, stack: list[PendingSpan], segments: list[str | CleanNode | SentenceBoundary]) -> None:
    target = stack[-1].chunks if stack else segments
    if isinstance(item, str):
        item = restore_symbol_placeholders(item)
        if not item:
            return
        if target and isinstance(target[-1], str):
            target[-1] += item
        else:
            target.append(item)
        return
    target.append(item)


def normalize_chunks(chunks: list[str | CleanNode | SentenceBoundary], schema: RuleSchema) -> list[str | CleanNode | SentenceBoundary]:
    placeholders: list[CleanNode | SentenceBoundary] = []
    text_parts: list[str] = []
    for chunk in chunks:
        if isinstance(chunk, str):
            text_parts.append(normalize_text_payload(strip_invalid_xml_chars(chunk), schema.entity_map))
            continue
        if isinstance(chunk, SentenceBoundary):
            placeholders.append(chunk)
            text_parts.append(f"\uFFF0{len(placeholders) - 1}\uFFF1")
            continue
        normalized_children = normalize_chunks(chunk.children, schema)
        placeholders.append(
            CleanNode(
                tag=chunk.tag,
                attrs=normalize_node_attrs(dict(chunk.attrs), schema.entity_map),
                children=normalized_children,
            )
        )
        text_parts.append(f"\uFFF0{len(placeholders) - 1}\uFFF1")
    combined = collapse_whitespace("".join(text_parts))
    if not combined and not placeholders:
        return []
    materialized: list[str | CleanNode | SentenceBoundary] = []
    last = 0
    for match in PLACEHOLDER_RE.finditer(combined):
        if match.start() > last:
            literal = combined[last:match.start()]
            if literal:
                materialized.append(literal)
        materialized.append(placeholders[int(match.group(1))])
        last = match.end()
    if last < len(combined):
        literal = combined[last:]
        if literal:
            materialized.append(literal)
    if materialized and isinstance(materialized[0], str):
        materialized[0] = materialized[0].lstrip()
    if materialized and isinstance(materialized[-1], str):
        materialized[-1] = materialized[-1].rstrip()
    return [item for item in materialized if not isinstance(item, str) or item]


def flatten_plain_text(chunks: list[str | CleanNode | SentenceBoundary]) -> str:
    parts: list[str] = []
    for chunk in chunks:
        if isinstance(chunk, str):
            parts.append(chunk)
            continue
        if isinstance(chunk, SentenceBoundary):
            continue
        for key in ("text", "transcription", "ins", "nr", "raw", "code", "lang"):
            if key in chunk.attrs:
                parts.append(chunk.attrs[key])
                break
        parts.append(flatten_plain_text(chunk.children))
    return "".join(parts)


def flatten_chunks(chunks: list[str | CleanNode | SentenceBoundary]) -> list[str]:
    parts: list[str] = []
    for chunk in chunks:
        if isinstance(chunk, str):
            parts.append(chunk)
            continue
        if isinstance(chunk, SentenceBoundary):
            continue
        for key in ("text", "transcription", "ins", "nr", "raw", "code"):
            if key in chunk.attrs:
                parts.append(chunk.attrs[key])
                break
        parts.extend(flatten_chunks(chunk.children))
    return parts


def collapse_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", strip_invalid_xml_chars(text)).strip()


def strip_invalid_xml_chars(text: str) -> str:
    return INVALID_XML_RE.sub("", text)


def chunks_contain_sentence_boundary(chunks: list[str | CleanNode | SentenceBoundary]) -> bool:
    for chunk in chunks:
        if isinstance(chunk, SentenceBoundary):
            return True
        if isinstance(chunk, CleanNode) and chunks_contain_sentence_boundary(chunk.children):
            return True
    return False


def count_words(text: str) -> int:
    return len(re.findall(r"(?i)(?:n't|'s|'m|'re|'ve|'ll|'d)\b|[^\W_]+(?:[-'][^\W_]+)*", text, re.UNICODE))
