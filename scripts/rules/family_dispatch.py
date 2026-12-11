from __future__ import annotations

import re

from families import editorial_comment, foreign, metadata, repair_normalization, uncertainty, untranscribed
from families.entities import normalize_text_payload, prepare_entity_text
from shared.models import Action
from rules.load_rule_schema import RuleSchema, SchemaRule, normalize_attr_key


ICE_ANCHOR_RE = re.compile(r"^<ICE-[A-Z]+:[^>]*>$", re.IGNORECASE)
IRELAND_ANCHOR_RE = re.compile(r"^<[sw]\d[a-z]-?\d{3}\$[^>]+>$", re.IGNORECASE)
SPEAKER_RE = re.compile(r"^<\$[^>]*>$", re.IGNORECASE)
OVERLAP_TOKEN_RE = re.compile(
    # "]" is treated everywhere as an equivalent of "[" -- the raw ICE source data
    # consistently typos the overlap bracket as "]" on both open ("<]>") and close
    # ("</]>", "</]1>") forms, never using "]" for anything else. Similarly "}" is
    # allowed a trailing group number ("</}5>" as a typo for "</{5>").
    r"^<(?:(?:/?\d*[\[\]])|(?:/?[\[\]]\s*\d*)|(?:/?\d*\{)|(?:/?\{\s*\d*)|(?:/?\}\s*\d*)|(?:\\\})|(?:`)|(?:\d+/[\[\]])|(?:\d+/\{)|(?:[\[\]]/\d+))>$",
    re.IGNORECASE,
)
TYPEFACE_VARIANT_RE = re.compile(r"^<(?P<close>/)?typeface:(?P<variant>[^>]+)>$", re.IGNORECASE)
ENTITY_TOKEN_RE = re.compile(r"^&(#[0-9]+|#x[0-9A-Fa-f]+|[A-Za-z][A-Za-z0-9_.:-]*);?$")

# --- Typographic/structural tag family --------------------------------------------------
# The raw ICE source data (plus an internal, pre-TEI-conversion pipeline stage) uses a
# grab-bag of short tag names and typo/alias spellings for a handful of typographic and
# structural concepts. All of it is collapsed directly onto real TEI actions here,
# independent of the CSV rule schema, so none of this depends on CSV row content.
def _hi_rend(rend: str) -> tuple[str, dict[str, str]]:
    return ("hi", {"rend": rend})


STRUCTURAL_OPEN_TARGETS: dict[str, tuple[str, dict[str, str]]] = {
    # italics: canonical short form ("it") plus alias spellings that fed into it in the
    # pre-TEI-conversion pipeline.
    "<it>": _hi_rend("italics"),
    "<italics>": _hi_rend("italics"),
    "<italic>": _hi_rend("italics"),
    "<lit>": _hi_rend("italics"),
    # <tf> is short for <typeface>; <roman> (roman type) is also a change of typeface
    # (ICE-Tags.ods: <hi rend="typeface">). Listed here so the rule schema's
    # "remove_label" for <roman> does not apply.
    "<tf>": _hi_rend("typeface"),
    "<roman>": _hi_rend("typeface"),
    "<bold>": _hi_rend("bold"),
    "<sp>": _hi_rend("superscript"),
    "<sb>": _hi_rend("subscript"),
    "<ul>": _hi_rend("underline"),
    "<smallcaps>": _hi_rend("smallcaps"),
    "<centre>": _hi_rend("centered"),
    "<typeface>": _hi_rend("typeface"),
    "<h>": ("head", {}),
    "<mention>": ("q", {}),
    "<footnote>": ("note", {}),
    "<marginalia>": ("note", {"place": "margin"}),
    "<delete>": ("del", {}),
    # Changed names and words (ICE-Tags.ods).
    "<@>": ("supplied", {"reason": "pseudonymization"}),
    # <quote_> pairs with the already-existing "<quote/>" close below (ICE_EA raw markup:
    # "<quote_><quote/>" always appear adjacent/empty in the source -- there's no separate
    # span of quoted text to wrap, just a "quotation starts here" cue).
    "<quote_>": ("quote", {}),
    # <X>...</X> marks "extra-corpus" text (bylines, quotations, asides not counted
    # toward the ICE sample). TEI has no dedicated element for this, so it maps to
    # <surplus> with a reason, which keeps the span machine-identifiable.
    "<X>": ("surplus", {"reason": "extra-corpus"}),
    # Synthetic markers emitted only by extractors/ea.py's preprocessing step (never raw
    # source text) for EA's sociolinguistic register tags ("<AmE/>gotten", "<slang/>...",
    # "<afr/>..." = Africanism, "<onom/>..." = onomatopoeia) -- self-closing, single-word
    # tags in the source with no TEI element for "register"; reuse <hi>, same as the
    # typographic variants above.
    "<ea-reg:AmE>": _hi_rend("AmE"),
    "<ea-reg:slang>": _hi_rend("slang"),
    "<ea-reg:afr>": _hi_rend("Africanism"),
    "<ea-reg:onom>": _hi_rend("onomatopoeia"),
}
STRUCTURAL_CLOSE_TARGETS: dict[str, str] = {
    "</it>": "hi", "<it/>": "hi", "</italics>": "hi", "</italic>": "hi", "</tf>": "hi", "</roman>": "hi",
    "</bold>": "hi", "</bold.>": "hi", "</old>": "hi",
    "</sp>": "hi", "</sp/>": "hi",
    "</sb>": "hi",
    "</ul>": "hi",
    "</smallcaps>": "hi",
    "</centre>": "hi",
    "</typeface>": "hi",
    "</h>": "head", "</h.>": "head",
    "</mention>": "q",
    "</footnote>": "note", "</footnote.>": "note", "<footnote/>": "note",
    "</marginalia>": "note",
    "</delete>": "del", "</del->": "del",
    "<quote/>": "quote", "</unquote>": "quote", "</qote>": "quote",
    "</@>": "supplied",
    "</X>": "surplus", "</x>": "surplus",
    "</ea-reg:AmE>": "hi", "</ea-reg:slang>": "hi", "</ea-reg:afr>": "hi", "</ea-reg:onom>": "hi",
}
# <fnr>...</fnr> (a footnote reference, e.g. "<fnr> <sp> 1 </sp> </fnr>") becomes
# <ref n="1"/>: the number goes into the attribute (entscheidung_ice-tags.xlsx: "keep as
# attribute"), so it is not counted as a word of the text.
FOOTNOTE_REF_OPEN = {"<fnr>"}
FOOTNOTE_REF_CLOSE = {"</fnr>", "</fr>"}
STRUCTURAL_DROP_CONTENT_OPEN: set[str] = set()
STRUCTURAL_DROP_CONTENT_CLOSE: set[str] = set()
STRUCTURAL_WRAPPER_ONLY_TAGS: set[str] = set()
STRUCTURAL_SKIP_TAGS = {"</sent>"}

# Pause markers -- <pause>'s legal TEI attribute is @type (a free classification token,
# via att.typed), not "dur"/"duration" (att.timed expects an ISO/xsd duration value,
# which "short"/"long" aren't).
PAUSE_DURATION_BY_LABEL = {
    "<,>": "short",
    "<,,>": "long",
    "<,.>": "long",
    "<,,,>": "long",
    "<,2>": "long",
    "<.,>": "long",
    "<...>": "long",
}

# Discontinuous words -- "<(> woon </(> <)> wooden spoon </)>": the form as written or
# spoken, then its normalized form. Only 8 occurrences in the corpus (ICE_Canada
# S1A-043/S1A-056, ICE_NZ W1B012, and ICE_Ireland W1B-004, which uses <(> alone, with no
# normalized form). families/tei_retarget.py keeps the first as plain text and drops the
# normalized form (entscheidung_ice-tags.xlsx).
DISCONTINUOUS_OPEN_TARGETS = {"<(>": "discontinuous", "<)>": "discontinuous_reg"}
DISCONTINUOUS_CLOSE_TARGETS = {"</(>": "discontinuous", "</)>": "discontinuous_reg"}

TEXT_ATTR_TAGS = {}
NODE_CHILD_TAGS = {
    "del",
    "editorialcomment",
    "foreign",
    "head",
    "hi",
    "incomplete",
    "normative_del",
    "normative_equ",
    "normative_ins",
    "note",
    "q",
    "quote",
    "supplied",
    "surplus",
    "title",
    "uncertain",
    "unclear",
    "untranscribed",
}
SKIP_NORMALIZED_TAGS = {"corpus", "p", "s", "subtext", "text"}


def dispatch_label(label: str, schema: RuleSchema) -> Action | list[Action]:
    if label == "</>":
        # Malformed close marker with no tag name -- the raw ICE source data uses this
        # when a transcriber closed whatever span was currently open (overlap, pause,
        # incomplete-word, etc.) without repeating its opening tag. Close the top of the
        # span stack regardless of tag, rather than requiring an exact tag-name match.
        return Action(kind="close", tag=None)
    if label in {"<I>", "</I>"}:
        return Action(kind="skip")
    if label == "<Besent>":
        # ICE_Singapore/Spoken/S1A-079.TXT (only occurrence in the corpus): "twice
        # before After <Besent> college Canada and national service" -- garbled,
        # unrecognizable token with no clear intended markup meaning; kept as
        # ordinary transcribed text rather than guessed at.
        return Action(kind="text", text="Besent")
    if label in STRUCTURAL_WRAPPER_ONLY_TAGS or label in STRUCTURAL_SKIP_TAGS:
        return Action(kind="skip")
    if label in FOOTNOTE_REF_OPEN:
        return Action(kind="open", tag="ref", mode="node_attr", attr_name="n")
    if label in FOOTNOTE_REF_CLOSE:
        return Action(kind="close", tag="ref")
    if label in STRUCTURAL_DROP_CONTENT_OPEN:
        return Action(kind="open", tag="drop", mode="drop")
    if label in STRUCTURAL_DROP_CONTENT_CLOSE:
        return Action(kind="close", tag="drop")
    if label in STRUCTURAL_OPEN_TARGETS:
        tag, attrs = STRUCTURAL_OPEN_TARGETS[label]
        return Action(kind="open", tag=tag, attrs=dict(attrs), mode="node_children")
    if label in STRUCTURAL_CLOSE_TARGETS:
        return Action(kind="close", tag=STRUCTURAL_CLOSE_TARGETS[label])
    if label in DISCONTINUOUS_OPEN_TARGETS:
        return Action(kind="open", tag=DISCONTINUOUS_OPEN_TARGETS[label], mode="node_children")
    if label in DISCONTINUOUS_CLOSE_TARGETS:
        return Action(kind="close", tag=DISCONTINUOUS_CLOSE_TARGETS[label])
    if label in PAUSE_DURATION_BY_LABEL:
        return Action(kind="self", tag="pause", attrs={"type": PAUSE_DURATION_BY_LABEL[label]})
    if ICE_ANCHOR_RE.match(label) or IRELAND_ANCHOR_RE.match(label) or SPEAKER_RE.match(label):
        return Action(kind="skip")
    if OVERLAP_TOKEN_RE.match(label):
        return Action(kind="skip")
    typeface_match = TYPEFACE_VARIANT_RE.match(label)
    if typeface_match:
        if label.startswith("</"):
            return Action(kind="close", tag="hi")
        return Action(kind="open", tag="hi", attrs={"rend": typeface_match.group("variant").strip().lower()}, mode="node_children")

    for family_action in (
        uncertainty.dispatch(label),
        untranscribed.dispatch(label),
        metadata.dispatch(label),
    ):
        if family_action is not None:
            return family_action

    rule = schema.find_rule(label)
    if rule is not None:
        action = _dispatch_rule_action(label, rule, schema)
        if action is not None:
            return action

    foreign_action = foreign.foreign_action(label)
    if foreign_action is not None:
        return foreign_action
    indigenous_action = foreign.indigenous_action(label)
    if indigenous_action is not None:
        return indigenous_action
    editorial_action = editorial_comment.dispatch(label)
    if editorial_action is not None:
        return editorial_action

    fallback = schema.fallback_decision(label)
    if fallback is not None:
        decision = fallback.decision.lower()
        if decision.startswith("remove"):
            return Action(kind="skip")
        if decision == "keep":
            return _action_from_replacement(label, label)

    if ENTITY_TOKEN_RE.match(label):
        return _entity_action(label, schema, rule)
    if label.startswith("<") and label.endswith(">"):
        return Action(kind="text", text=label)
    return Action(kind="text", text=label)


def _dispatch_rule_action(label: str, rule: SchemaRule, schema: RuleSchema) -> Action | list[Action] | None:
    if rule.family == "repair_normalization":
        action = repair_normalization.dispatch(label)
        if action is not None:
            return action
        # Not one of the clean, well-formed markers repair_normalization.dispatch()
        # recognizes -- fall through to the generic surface_action/replacement
        # handling below, which covers the corrupted/merged-with-text variants.
    if rule.family == "editorial_comment":
        action = editorial_comment.dispatch(label)
        if action is not None:
            return action
    if rule.family == "foreign":
        action = foreign.foreign_action(label)
        if action is not None:
            return action
        action = foreign.action_from_legacy_replacement(rule.replacement)
        if action is not None:
            return action
    if rule.family == "indigenous":
        action = foreign.indigenous_action(label)
        if action is not None:
            return action
    if rule.family == "metadata":
        action = metadata.dispatch(label)
        if action is not None:
            return action
    if rule.family == "entity":
        return _entity_action(label, schema, rule)
    if rule.surface_action == "remove_label":
        return Action(kind="skip")
    if rule.surface_action == "remove_span":
        if label.startswith("</"):
            return Action(kind="close", tag="drop")
        if label.endswith("/>"):
            return Action(kind="skip")
        return Action(kind="open", tag="drop", mode="drop")
    if rule.surface_action == "strip_angle_brackets_keep_text":
        return Action(kind="text", text=(rule.replacement or label[1:-1]).strip())
    if rule.surface_action == "preserve_raw":
        return Action(kind="self", tag=_pending_tag_for_family(rule.family), attrs={"raw": label})
    if rule.surface_action == "route_module":
        return Action(kind="self", tag=_pending_tag_for_family(rule.family), attrs={"raw": label})
    if rule.surface_action in {"keep_label", "replace_label"}:
        replacement = label if rule.surface_action == "keep_label" else (rule.replacement or "")
        if rule.family == "repair_normalization":
            return _actions_from_replacement(label, replacement, schema)
        return _action_from_replacement(label, replacement)
    if rule.surface_action == "decode_entity":
        return _entity_action(label, schema, rule)
    return None


def _entity_action(label: str, schema: RuleSchema, rule: SchemaRule | None) -> Action:
    if rule is not None:
        if rule.surface_action == "remove_label":
            return Action(kind="skip")
        replacement = (rule.replacement or "").strip()
        if replacement.startswith("<"):
            return _action_from_replacement(label, replacement)
        return Action(
            kind="text",
            text=prepare_entity_text(label, replacement=replacement, surface_action=rule.surface_action),
        )
    return Action(kind="text", text=prepare_entity_text(label))


REPLACEMENT_TAG_RE = re.compile(r"(<[^<>]+>)")


def _actions_from_replacement(raw_label: str, replacement: str | None, schema: RuleSchema) -> list[Action]:
    # Some repair_normalization CSV replacements repair a raw marker where a real
    # transcript word got glued onto its own open/close tag (e.g. "you /->" for the
    # legitimate pair "you" + "</->"). A single Action can't express "emit this text,
    # then perform this open/close" -- split on embedded tags and dispatch each part
    # separately (recursing through dispatch_label so e.g. an embedded "</[>" is still
    # recognized as an overlap marker, not a literal unknown tag).
    token = (replacement or raw_label).strip()
    if not token:
        return [Action(kind="skip")]
    parts = [part for part in REPLACEMENT_TAG_RE.split(token) if part]
    actions: list[Action] = []
    for part in parts:
        if part.startswith("<") and part.endswith(">"):
            # Recurse through dispatch_label (not the generic literal-tag-name parser)
            # so repair_normalization's symbolic tag names (e.g. "</->" -> tag
            # "normative_del", not literal "-") resolve to the same tag the matching
            # open action pushed onto the span stack.
            nested = dispatch_label(part, schema)
            actions.extend(nested if isinstance(nested, list) else [nested])
        else:
            text = part.strip()
            if text:
                actions.append(Action(kind="text", text=text))
    return actions or [Action(kind="skip")]


def _action_from_replacement(raw_label: str, replacement: str | None) -> Action:
    token = (replacement or raw_label).strip()
    if not token:
        return Action(kind="skip")
    pair_match = re.match(r"^<([A-Za-z_:-][A-Za-z0-9_.:-]*)([^>]*)></\1>$", token)
    if pair_match:
        tag = pair_match.group(1).lower()
        attrs = {normalize_attr_key(key.lower()): value for key, value in re.findall(r'([A-Za-z_:-][A-Za-z0-9_.:-]*)="([^"]*)"', pair_match.group(2))}
        if tag in SKIP_NORMALIZED_TAGS:
            return Action(kind="skip")
        return Action(kind="self", tag=tag, attrs=attrs)
    parsed_kind, tag, attrs, text = RuleSchema.parse_replacement(RuleSchema, token)
    if parsed_kind == "text":
        return Action(kind="text", text=text or token)
    if parsed_kind == "close":
        if tag in SKIP_NORMALIZED_TAGS:
            return Action(kind="skip")
        return Action(kind="close", tag=tag)
    if parsed_kind == "open":
        assert tag is not None
        if tag in SKIP_NORMALIZED_TAGS:
            return Action(kind="skip")
        if tag == "pause":
            return Action(kind="self", tag="pause", attrs=attrs)
        if tag in TEXT_ATTR_TAGS:
            attr_name = TEXT_ATTR_TAGS[tag]
            default_payload = attrs.get(attr_name, "")
            attrs = dict(attrs)
            attrs.pop(attr_name, None)
            return Action(
                kind="open",
                tag=tag,
                attrs=attrs,
                mode="node_attr",
                attr_name=attr_name,
                default_payload=None if default_payload == "..." else default_payload,
            )
        if tag in NODE_CHILD_TAGS:
            return Action(kind="open", tag=tag, attrs=attrs, mode="node_children")
        return Action(kind="self", tag=tag, attrs=attrs)
    return Action(kind="text", text=token)


def _pending_tag_for_family(family: str) -> str:
    mapping = {
        "anomaly": "anomaly",
        "boundary_marker": "pending",
        "linebreak_layout_artifact": "pending",
        "metadata": "metadata",
        "speaker_marker": "speaker_marker",
        "structural_markup": "structural",
    }
    return mapping.get(family, "pending")
