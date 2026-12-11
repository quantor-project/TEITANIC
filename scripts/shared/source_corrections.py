from __future__ import annotations

"""Deterministic raw-source corrections applied before general tag dispatch."""

import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable


TAG_RE = re.compile(r"<[^<>\n]+>")
RAW_OPEN_RE = re.compile(r"^<(?P<tag>[A-Za-z][A-Za-z0-9_.:-]*)>$")
RAW_CLOSE_RE = re.compile(r"^</(?P<tag>[A-Za-z][A-Za-z0-9_.:-]*)>$")
ANCHOR_OR_MARKER_RE = re.compile(r"^<(?:/?I|\$[^>]*|ICE-[A-Z]+:[^>]*)>$", re.IGNORECASE)

ReplacementValue = str | Callable[[re.Match[str]], str]


@dataclass(frozen=True)
class RegexCorrectionRule:
    name: str
    pattern: re.Pattern[str]
    replacement: ReplacementValue


@dataclass
class WrapperState:
    tag: str
    saw_material: bool = False


@dataclass
class SourceCorrectionTracker:
    counts: Counter[str] = field(default_factory=Counter)
    sample_before: dict[str, str] = field(default_factory=dict)
    sample_after: dict[str, str] = field(default_factory=dict)
    current_source_path: str = ""
    current_canonical_file_id: str = ""
    entries: list[dict[str, str]] = field(default_factory=list)

    def set_context(self, source_path: str, canonical_file_id: str) -> None:
        self.current_source_path = source_path
        self.current_canonical_file_id = canonical_file_id

    def record(self, rule_name: str, before_text: str, start: int, end: int, replacement: str) -> None:
        self.counts[rule_name] += 1
        raw_snippet = context_snippet(before_text, start, end)
        self.entries.append(
            {
                "SourcePath": self.current_source_path,
                "CanonicalFileId": self.current_canonical_file_id,
                "RuleName": rule_name,
                "RuleCategory": "inherited_source_correction",
                "RawSnippet": raw_snippet,
                "InterpretedCorrection": replacement,
                "OutputImpact": "source text normalized before XML generation",
                "Confidence": "high",
                "ReviewerStatus": "auto_applied_reviewed_rule",
                "SourceTextCorrectionApplied": "true",
                "StructuralBoundaryProtectionApplied": "false",
                "OutputTransformationApplied": "true",
                "ManualReviewRequired": "false",
                "Notes": "Deterministic source correction.",
            }
        )
        if rule_name in self.sample_before:
            return
        self.sample_before[rule_name] = raw_snippet
        updated = before_text[:start] + replacement + before_text[end:]
        self.sample_after[rule_name] = context_snippet(updated, start, start + len(replacement))

    def record_manual_review(
        self,
        rule_name: str,
        before_text: str,
        start: int,
        end: int,
        interpreted_correction: str,
        confidence: str,
        reviewer_status: str,
        manual_review_required: bool = True,
    ) -> None:
        """Log a case for review. With manual_review_required=False the case is logged with
        its resolution but is not a release blocker (it was reviewed, or its output was
        checked to be right)."""
        self.counts[rule_name] += 1
        raw_snippet = context_snippet(before_text, start, end)
        is_boundary_protection = rule_name.startswith("boundary_interaction:forced_")
        self.entries.append(
            {
                "SourcePath": self.current_source_path,
                "CanonicalFileId": self.current_canonical_file_id,
                "RuleName": rule_name,
                "RuleCategory": "boundary_annotation_interaction" if is_boundary_protection else "manual_review_required",
                "RawSnippet": raw_snippet,
                "InterpretedCorrection": interpreted_correction,
                "OutputImpact": "structural boundary protected during XML generation" if is_boundary_protection else "manual review issue logged; no automatic source text correction",
                "Confidence": confidence,
                "ReviewerStatus": reviewer_status,
                "SourceTextCorrectionApplied": "false",
                "StructuralBoundaryProtectionApplied": "true" if is_boundary_protection else "false",
                "OutputTransformationApplied": "true" if is_boundary_protection else "false",
                "ManualReviewRequired": "true" if manual_review_required else "false",
                "Notes": "Boundary/annotation interaction was logged with explicit provenance." if is_boundary_protection else ("Manual-review case logged; no automatic source text correction was applied." if manual_review_required else "Reviewed case; output checked, no source text correction needed."),
            }
        )
        self.sample_before.setdefault(rule_name, raw_snippet)
        self.sample_after.setdefault(rule_name, "")

    def record_output_transformation(
        self,
        rule_name: str,
        before_text: str,
        start: int,
        end: int,
        interpreted_correction: str,
        output_impact: str,
        confidence: str = "high",
    ) -> None:
        self.counts[rule_name] += 1
        raw_snippet = context_snippet(before_text, start, end)
        self.entries.append(
            {
                "SourcePath": self.current_source_path,
                "CanonicalFileId": self.current_canonical_file_id,
                "RuleName": rule_name,
                "RuleCategory": "residual_marker_cleanup",
                "RawSnippet": raw_snippet,
                "InterpretedCorrection": interpreted_correction,
                "OutputImpact": output_impact,
                "Confidence": confidence,
                "ReviewerStatus": "auto_applied_release_rule",
                "SourceTextCorrectionApplied": "false",
                "StructuralBoundaryProtectionApplied": "false",
                "OutputTransformationApplied": "true",
                "ManualReviewRequired": "false",
                "Notes": "Release output transformation applied without changing the source file.",
            }
        )
        self.sample_before.setdefault(rule_name, raw_snippet)
        self.sample_after.setdefault(rule_name, interpreted_correction)

    def merge_from(self, other: SourceCorrectionTracker) -> None:
        self.counts.update(other.counts)
        self.entries.extend(other.entries)
        for rule_name, sample in other.sample_before.items():
            self.sample_before.setdefault(rule_name, sample)
        for rule_name, sample in other.sample_after.items():
            self.sample_after.setdefault(rule_name, sample)

    def total_count(self) -> int:
        return sum(self.counts.values())

    def rows(self) -> list[dict[str, str]]:
        rows: list[dict[str, str]] = []
        for entry in self.entries:
            rows.append(dict(entry))
        return sorted(rows, key=lambda row: (row["SourcePath"], row["CanonicalFileId"], row["RuleName"], row["RawSnippet"]))


LABEL_TYPO_RULES = [
    RegexCorrectionRule(
        "label_typo:mention_it_opener",
        re.compile(r"<mention\s+<It>\s*>"),
        "<mention> <it>",
    ),
    RegexCorrectionRule(
        "label_typo:unclear_del_opener",
        re.compile(r"<unclear\s+<del>\s*>"),
        "<unclear> <del>",
    ),
    RegexCorrectionRule(
        "label_typo:del_unc_opener",
        re.compile(r"<del\s+<unc>\s*>"),
        "<del> <unc>",
    ),
    RegexCorrectionRule(
        "label_typo:capital_it_opener",
        re.compile(r"<It>"),
        "<it>",
    ),
    RegexCorrectionRule(
        "label_typo:o_self_close",
        re.compile(r"<O/>"),
        "</O>",
    ),
    RegexCorrectionRule(
        "label_typo:quote_self_close",
        re.compile(r"<quote/>", re.IGNORECASE),
        "</quote>",
    ),
    RegexCorrectionRule(
        "label_typo:indig_marathi_close",
        re.compile(r"</indig=Marathi>", re.IGNORECASE),
        "</indig>",
    ),
    RegexCorrectionRule(
        # ICE_GB icegb_spoken.txt S1A-092 (only occurrence): "Yeah <,> <ucnlear-words> <,>"
        # -- transposed letters in the standalone <unclear-words> marker.
        "label_typo:unclear_words_transposed",
        re.compile(r"<ucnlear-words>"),
        "<unclear-words>",
    ),
    RegexCorrectionRule(
        # ICE_Philippines (19 occurrences, e.g. W1B-015 "</p> </I> <subtext. 10> <I>"):
        # a human-readable label between two subtext blocks, spelled "<subtext.2>",
        # "<subtext 2>", "<subtext. 10>" or "<subtext .10>". The subtext is already
        # identified by <I> and the ICE tags' subtext field, so the label is dropped.
        "label_typo:subtext_label",
        re.compile(r"<subtext\s*\.?\s*\d+>"),
        "",
    ),
    RegexCorrectionRule(
        # ICE_Canada S1B-002 "<O> laugh </O  </[2> >" and S1B-012 "<unclear> word
        # </unclear  </[> >": an overlap close typed inside a closing tag before its ">".
        "label_typo:overlap_close_inside_close_tag",
        re.compile(r"</(O|unclear)\s+(</\[\d*>)\s*>"),
        lambda match: match.expand(r"</\1> \2"),
    ),
    RegexCorrectionRule(
        # ICE_GB spoken marks laughter with a standalone "<laugh>" (529x) or "<laughter>"
        # (197x) that is never closed; neither tag occurs in any other component. As an
        # opener it swallowed the rest of the unit into <gap><desc>. Rewritten to the
        # standard ICE "<O> laugh </O>", which becomes <vocal type="laugh"/>. (NZ's
        # "<laughs>...</laughs>" is a real closed span and is not touched.)
        "label_typo:gb_standalone_laugh",
        re.compile(r"<(laugh|laughter)>"),
        lambda match: match.expand(r"<O> \1 </O>"),
    ),
    RegexCorrectionRule(
        # The only two standalone "<laughs>" (no closer, no words): ICE_GB S1A-091 #321
        # (a unit that is just "<laughs>") and ICE_Ireland S1B-019 "Oh right <laughs>".
        # Must run before the NZ span rules below.
        "label_typo:standalone_laughs",
        re.compile(r"^(\s*)<laughs>(\s*)$|(Oh right )<laughs>(?=\s*$)"),
        lambda match: f"{match.group(1) or match.group(3) or ''}<O> laughs </O>{match.group(2) or ''}",
    ),
    RegexCorrectionRule(
        # ICE_NZ "<laughs> words </laughs>" (1,449x, all closed, 5,291 words): speech
        # while laughing. As an untranscribed span the words went into <gap><desc> and
        # left the text. The words are kept as text, marked by start/end markers in the
        # existing Canada convention ("<O> laugh starts </O> ... <O> laugh ends </O>",
        # -> <vocal type="laugh-starts"/>/<vocal type="laugh-ends"/>). A wrapping
        # element is not possible: 58 spans cross unit boundaries, some cross overlaps.
        "label_typo:nz_laughs_span_start",
        re.compile(r"<laughs>"),
        "<O> laugh starts </O>",
    ),
    RegexCorrectionRule(
        "label_typo:nz_laughs_span_end",
        re.compile(r"</laughs>"),
        "<O> laugh ends </O>",
    ),
    RegexCorrectionRule(
        # ICE_GB spoken (9x, e.g. S1A-065 "What if it stopped <unintelligible>"): a
        # standalone marker, never closed, used nowhere else. As an opener it pulled the
        # following text into <unclear>. Treated like an empty <unclear>.
        "label_typo:gb_standalone_unintelligible",
        re.compile(r"<unintelligible>"),
        "<unclear> </unclear>",
    ),
    RegexCorrectionRule(
        # ICE_Jamaica S1B-025 (only occurrence): "<unclear> words</unlear>".
        "label_typo:unclear_missing_c",
        re.compile(r"</unlear>"),
        "</unclear>",
    ),
    RegexCorrectionRule(
        # ICE_HK S1A-085 (only occurrence): "<unclear word> one word </unclear word>".
        "label_typo:unclear_with_word_suffix",
        re.compile(r"<(/?)unclear word>"),
        lambda match: match.expand(r"<\1unclear>"),
    ),
    RegexCorrectionRule(
        # ICE_Jamaica S2A-033 (only occurrence): "wanna play<,,><long- pause>".
        "label_typo:long_pause_spelled_out",
        re.compile(r"<long- pause>"),
        "<,,>",
    ),
    RegexCorrectionRule(
        # ICE_Canada S1B-027 (only occurrence): "questions <{2> <[2> <about this/[2>" --
        # the overlapping words merged into the overlap close tag.
        "label_typo:words_merged_into_overlap_close",
        re.compile(r"<about this/\[2>"),
        "about this </[2>",
    ),
    RegexCorrectionRule(
        # ICE_Ireland S1B-019 (only occurrence): "discussed eight novels <break in tape>"
        # -- a transcriber comment written as a tag instead of in <&>...</&>.
        "label_typo:comment_as_tag",
        re.compile(r"<break in tape>"),
        "<&> break in tape </&>",
    ),
    RegexCorrectionRule(
        # ICE_India S1B-008 (only occurrence): "<m Revolution m> you have studied" --
        # no ICE tag "m" exists and the intended markup is unclear; keep the word only.
        "label_typo:unknown_m_wrapper",
        re.compile(r"<m Revolution m>"),
        "Revolution",
    ),
    RegexCorrectionRule(
        # ICE_Canada S1B-062 (2x): "<@> <@> Jane </@> 's </@>" -- a possessive pseudonym
        # wrapped twice. Merge into one pseudonym "Jane 's".
        "label_typo:pseudonym_nested_possessive",
        re.compile(r"<@>\s*<@>([^<>]*?)</@>([^<>]*?)</@>"),
        lambda match: match.expand(r"<@>\1\2</@>"),
    ),
    RegexCorrectionRule(
        # ICE_Jamaica S1B-011 (17x, e.g. "<@> Gabrielle<@></X>") and ICE_Philippines
        # S1A-073 ("Mr <@> Jerome <@>"): a pseudonym closed with a second opener. No
        # "<"/">" may occur in between, so a properly closed pair never matches, and the
        # name must not be blank (that would be the nested form above).
        "label_typo:pseudonym_closed_with_opener",
        re.compile(r"<@>(\s*[^<>\s][^<>]{0,39}?)<@>"),
        lambda match: match.expand(r"<@>\1</@>"),
    ),
    RegexCorrectionRule(
        # ICE_Canada W1B-017 "<@> Jennifer MacDonald/@>", W1B-030 "<@> Simon/@>" and
        # "<@> Jake Meisel/@>": the closing tag typed without its "<".
        "label_typo:pseudonym_close_missing_angle",
        re.compile(r"(?<=[A-Za-z])/@>"),
        " </@>",
    ),
    RegexCorrectionRule(
        # ICE_Canada S1B-065 (only occurrence): "<@> Redline> <@> Cryozine </@>" -- the
        # first pseudonym's "</@" is missing, leaving a bare ">".
        "label_typo:pseudonym_close_reduced_to_angle",
        re.compile(r"<@> Redline> <@>"),
        "<@> Redline </@> <@>",
    ),
    RegexCorrectionRule(
        # ICE_Canada S1B-022 (only occurrence): "<@> Samuel Derry> </@>" -- stray ">".
        "label_typo:pseudonym_stray_angle",
        re.compile(r"<@> Samuel Derry> </@>"),
        "<@> Samuel Derry </@>",
    ),
    RegexCorrectionRule(
        # ICE_Canada S2A-062 (only occurrence): "<@> >Andrew Pepper</@>" -- stray ">".
        "label_typo:pseudonym_stray_angle",
        re.compile(r"<@> >Andrew Pepper</@>"),
        "<@> Andrew Pepper</@>",
    ),
    RegexCorrectionRule(
        # HK W2A-035 "<&> Chinese translations </&dollar;>".
        "label_typo:editorial_close_dollar",
        re.compile(r"</&dollar;>"),
        "</&>",
    ),
    RegexCorrectionRule(
        # HK S1B-067 "<&> End of recording / &>".
        "label_typo:editorial_close_spaced_slash",
        re.compile(r"(?<![<\w])/ &>"),
        "</&>",
    ),
    RegexCorrectionRule(
        "label_typo:h_dot_close",
        re.compile(r"</h\.>", re.IGNORECASE),
        "</h>",
    ),
    RegexCorrectionRule(
        "label_typo:editorial_comment_missing_open_close_angle",
        re.compile(r"<&laughing</&>", re.IGNORECASE),
        "<&> laughing </&>",
    ),
    RegexCorrectionRule(
        # "was uh <,> < > le </.>" -- a blank "< >" immediately before an unmatched
        # </.> and a cut-off word ("le", from the surrounding conversation about
        # "Leon"). No <.> opens anywhere earlier, so this is a dropped-comma typo for
        # the incomplete-word opener, not a stray marker.
        "label_typo:blank_marker_as_incomplete_open",
        re.compile(r"< > (?=le </\.>)"),
        "<.> ",
    ),
    RegexCorrectionRule(
        # "Section).< >#> c)" -- every other lettered item in this document is
        # introduced by a clean <#> text-unit marker; here it's corrupted into
        # "< >" immediately glued to a leftover "#>". Repairing it to <#> both
        # restores the intended (already-"removed") marker and stops "#>" from
        # leaking into the sentence as literal text.
        "label_typo:corrupted_hash_boundary",
        re.compile(r"< >#>"),
        "<#>",
    ),
    RegexCorrectionRule(
        # "<{> <[> each of us has </[> ... <$B> </> Ten </[> </{>" -- the outer <{>
        # deliberately stays open across the speaker-turn boundary (simultaneous
        # speech), and B's turn needs its own <[>...</[> wrapper around "Ten". "</>"
        # sits exactly where that opening <[> belongs, immediately before a real
        # </[> -- a missing/errant slash typo, not a close of anything.
        "label_typo:overlap_open_written_as_close",
        re.compile(r"</> Ten </\[>"),
        "<[> Ten </[>",
    ),
    RegexCorrectionRule(
        # "<.> Cub </.> Cubans ... <> efficien </> efficiency" -- same incomplete-word
        # pattern as "Cub"/"Cubans" repeats for "efficien"/"efficiency", but both the
        # opener (<> instead of <.>) and closer (</> instead of </.>) are malformed here.
        "label_typo:incomplete_pair_missing_dot",
        re.compile(r"<> efficien </>"),
        "<.> efficien </.>",
    ),
    RegexCorrectionRule(
        # ICE_India W1a-012.txt (only occurrence): "3<)> <?> Conners </?> of rivers" --
        # a numbered list item ("4) Government contribution ..." follows) whose ")" was
        # typed as the discontinuous-word marker <)>, which is never closed.
        "label_typo:list_number_as_discontinuous_marker",
        re.compile(r"3<\)> <\?> Conners"),
        "3) <?> Conners",
    ),
    RegexCorrectionRule(
        # ICE_India W2a-004.txt (only occurrence): "<O> ... IL. ( 1993 </)> </O>" -- the
        # citation's closing ")" typed as the discontinuous-word close marker </)>,
        # with no <)> opening it.
        "label_typo:paren_as_discontinuous_close",
        re.compile(r"IL\. \( 1993 </\)>"),
        "IL. ( 1993 )",
    ),
    RegexCorrectionRule(
        # ICE_GB icegb_written.txt (only occurrence in the corpus): "...case of the
        # &lsquo; Poly-Vee &rs Poly-Vee i belt ." -- the same paragraph uses the correct
        # "&lsquo; Poly-Vee &rsquo;" pattern twice earlier; "&rs" is a truncated
        # "&rsquo;" (missing "quo;"), not a genuine ambiguous entity.
        "entity_typo:truncated_rsquo",
        re.compile(r"Poly-Vee &rs Poly-Vee"),
        "Poly-Vee &rsquo; Poly-Vee",
    ),
    RegexCorrectionRule(
        # ICE_Jamaica W2A-007.TXT (only occurrence): "' &he was the representative of
        # the black population." -- a stray literal "&" typo immediately before the
        # real word opening a quoted sentence, not an entity reference (there is no
        # standard or corpus entity this could be a truncation of). The same "stray &
        # before a sentence-initial word" pattern recurs in three other ICE_Jamaica
        # written texts below (W2A-013, W2B-016, W2F-010).
        "entity_typo:stray_ampersand_before_word",
        re.compile(r"' &he was the representative"),
        "' he was the representative",
    ),
    RegexCorrectionRule(
        # ICE_Jamaica W2A-013.TXT (only occurrence): "1. &It is not a new racialism".
        "entity_typo:stray_ampersand_before_word",
        re.compile(r"1\. &It is not a new racialism"),
        "1. It is not a new racialism",
    ),
    RegexCorrectionRule(
        # ICE_Jamaica W2B-016.TXT (only occurrence): "<quote> &about the history of my
        # people".
        "entity_typo:stray_ampersand_before_word",
        re.compile(r"<quote> &about the history of my people"),
        "<quote> about the history of my people",
    ),
    RegexCorrectionRule(
        # ICE_Jamaica W2F-010.TXT (only occurrence): "&Christ, they were allowing
        # greed to kill their love and marriage." -- an exclamatory sentence-initial
        # "Christ," not a quotation of scripture, so no entity was ever intended here.
        "entity_typo:stray_ampersand_before_word",
        re.compile(r"&Christ, they were allowing greed"),
        "Christ, they were allowing greed",
    ),
    RegexCorrectionRule(
        # ICE_Jamaica W2A-018.TXT (only occurrence): "<fnr> <sp> 2 </sp> </fnr>
        # <footnote> <ICE-JA:W2A-018#84:1> <ICE-JA:W2A-018:2. Many of those who
        # graduate ..." -- a malformed, never-closed anchor-like fragment (missing
        # the "#" before the number, and no ">" on the same line, so it never
        # tokenizes as a real tag and leaks as literal text). It sits exactly where
        # the footnote's own number ("2", matching the <sp>2</sp> reference) would
        # restate itself, but garbled into anchor-like syntax; dropped entirely, same
        # as the two well-formed ICE anchors immediately flanking it.
        "boundary_typo:malformed_unclosed_anchor",
        re.compile(r"<ICE-JA:W2A-018:2\. "),
        "",
    ),
]

SPACING_RULES = [
    RegexCorrectionRule(
        # "<ul > President :", "<quote > ...", "</quote >", "<unclear >", "</h >"
        # (ICE_India, ICE_Jamaica, ICE_Ireland): whitespace before ">" in a tag name.
        "spacing:known_tag_trailing_space",
        re.compile(r"<(/?)(ul|quote|unclear|h)\s+>"),
        lambda match: match.expand(r"<\1\2>"),
    ),
    RegexCorrectionRule(
        "spacing:uncertain_open_spaced",
        re.compile(r"<\s+\?\s+>"),
        "<?>",
    ),
    RegexCorrectionRule(
        "spacing:uncertain_close_spaced",
        re.compile(r"</\s+\?\s+>"),
        "</?>",
    ),
    RegexCorrectionRule(
        # "<}> <- > to </-> <=> to </=> </}>" (ICE_Jamaica about 810x, ICE_India 22x): a
        # space inside the normative-deletion opener. Unrecognised, it leaked into the
        # text as "<- >" and left the </-> unmatched.
        "spacing:repair_open_spaced",
        re.compile(r"<-\s+>"),
        "<->",
    ),
    RegexCorrectionRule(
        "spacing:repair_close_spaced",
        re.compile(r"</-\s+>"),
        "</->",
    ),
    RegexCorrectionRule(
        "spacing:ul_close_trailing_space",
        re.compile(r"</ul\s+>", re.IGNORECASE),
        "</ul>",
    ),
    RegexCorrectionRule(
        "spacing:o_open_trailing_space",
        re.compile(r"<O\s+>"),
        "<O>",
    ),
    RegexCorrectionRule(
        "spacing:o_close_trailing_space",
        re.compile(r"</O\s+>"),
        "</O>",
    ),
    RegexCorrectionRule(
        "spacing:w_close_leading_space",
        re.compile(r"<\s+/w>", re.IGNORECASE),
        "</w>",
    ),
    RegexCorrectionRule(
        "spacing:bold_close_leading_space",
        re.compile(r"<\s+/bold>", re.IGNORECASE),
        "</bold>",
    ),
    RegexCorrectionRule(
        "spacing:p_close_leading_space",
        re.compile(r"<\s+/p>", re.IGNORECASE),
        "</p>",
    ),
    RegexCorrectionRule(
        "spacing:i_close_leading_space",
        re.compile(r"<\s+/I>", re.IGNORECASE),
        "</I>",
    ),
    RegexCorrectionRule(
        "spacing:repair_close_eq_leading_space",
        re.compile(r"<\s+/=>"),
        "</=>",
    ),
    RegexCorrectionRule(
        "spacing:repair_close_brace_inner_space",
        re.compile(r"</\s+}>"),
        "</}>",
    ),
    RegexCorrectionRule(
        # Any other whitespace inside a one-symbol tag: "<? >", "< . > mira </ . >",
        # "< &> left margin", "<= >", "< ->", "</? >", "< / .>".
        "spacing:symbol_tag_inner_space",
        re.compile(r"<(?=[^<>\n]*\s)\s*(/?)\s*([-=+?&.}])\s*>"),
        lambda match: match.expand(r"<\1\2>"),
    ),
    RegexCorrectionRule(
        # "< w> 'appen </w>", "< {> <-> fantisies", "< #>", "you<\n#>They", "< $A>"
        # (ICE_Jamaica, ICE_HK): whitespace before a marker tag's name. These were left in
        # the text as "&lt; w&gt;" etc.
        "spacing:marker_tag_leading_space",
        re.compile(r"<\s+(#|w|\{|\$[A-Z]+)>"),
        lambda match: match.expand(r"<\1>"),
    ),
    RegexCorrectionRule(
        # "<{1 > <[1> <,,> </[1>" (ICE_HK): whitespace after an overlap tag's number.
        "spacing:overlap_tag_trailing_space",
        re.compile(r"<([\[{]\d*)\s+>"),
        lambda match: match.expand(r"<\1>"),
    ),
    RegexCorrectionRule(
        # "<}> <-> <is /-> <=> what happens is </=> </}>", "<=> <five or six/=> </}>"
        # (ICE_Canada spoken): the "<" of the closer moved in front of the words.
        "malformed:closer_lt_before_word",
        re.compile(r"<(\w[^<>/\n]*?)\s*/([-=+])>"),
        lambda match: match.expand(r"\1 </\2>"),
    ),
    RegexCorrectionRule(
        # "<+> okay/+>", "<&> musical interlude /&>": a closer without its "<".
        "malformed:closer_missing_lt",
        re.compile(r"(?<!<)/([-=+&]|O)>"),
        lambda match: match.expand(r"</\1>"),
    ),
    RegexCorrectionRule(
        # "</=> </} used to feel", "</-<=>", "</- <+>", "<O> agrees </O Okay",
        # "</O. <&>": a closer without its ">".
        "malformed:closer_missing_gt",
        re.compile(r"</([-=+?&.}*]|O|X|h|it|bold|quote|indig|foreign|unclear|ul|w|mention|sb|sp)(?=\s|<|[.,]|$)"),
        lambda match: match.expand(r"</\1>"),
    ),
    RegexCorrectionRule(
        # "<=> Europe </=+>", "<+> going to </=+>": the closer takes its opener's kind.
        "malformed:double_kind_closer",
        re.compile(r"<([=+])>([^<]*)</=\+>"),
        lambda match: match.expand(r"<\1>\2</\1>"),
    ),
    RegexCorrectionRule(
        # "<}> <-> man <-> </-><+> men </+> </}>" (ICE_Ireland, ICE_Jamaica written): the
        # opener repeated and then the right closer.
        "malformed:deletion_opener_repeated_before_closer",
        re.compile(r"<->([^<>]*?\S)\s*<->\s*</->"),
        lambda match: match.expand(r"<->\1 </->"),
    ),
    RegexCorrectionRule(
        # "<*> mu<*/>A", "<*> star<*/>" (ICE_India written): symbol closer as <*/>.
        "malformed:symbol_closer_slash_last",
        re.compile(r"<\*/>"),
        "</*>",
    ),
    RegexCorrectionRule(
        # "5<*>equal to or less than<*></*>pH" (ICE_India w2a034).
        "malformed:symbol_closer_as_empty_span",
        re.compile(r"(<\*>[^<>]*)<\*></\*>"),
        lambda match: match.expand(r"\1</*>"),
    ),
    RegexCorrectionRule(
        # "<UL> TIMOTHY TAM </UL>" (ICE_HK), "</BOLD>", "<Bold>" (ICE_India): upper-case tag names.
        "malformed:upper_case_tag_name",
        re.compile(r"<(/?)(BOLD|Bold|UL)>"),
        lambda match: f"<{match.group(1)}{match.group(2).lower()}>",
    ),
    RegexCorrectionRule(
        # "<&> to waitress)", "<&> member of the judging panel):" (ICE_Singapore spoken):
        # an editorial comment closed with ")". Only when no </&> follows in the same run
        # of text ("<&> serial numbers 1) to 3) are on the left margin </&>"), and only
        # with some text before the ")": in Ireland W2A-024 "(<&> equation inserted <&>)"
        # the second <&> is a typo for </&>, not an empty comment.
        "malformed:editorial_closed_by_paren",
        re.compile(r"<&>(\s*[^<>()\s][^<>()]*?)\)(?![^<]*</&>)"),
        lambda match: match.expand(r"<&>\1</&>"),
    ),
    # ICE-EA (one row per text, so an unclosed tag swallows the rest of the text).
    RegexCorrectionRule(
        # "<.>it's<+>its</+>", "<.>West <.>German><+>Germany</+>", "<->it><+>them</+>":
        # the deletion before an insertion opened with <.> (or a stray ">" for its closer).
        "malformed:ea_deletion_before_insertion",
        re.compile(r"<\.>([^<>]*?\S)>?<\+>|<->([^<>]*?\S)><\+>"),
        lambda match: f"<->{match.group(1) or match.group(2)}</-><+>",
    ),
    RegexCorrectionRule(
        # "<.>we can>/> change", "<.>and use the drawing>-/> for", "<.>as I<->/</-> have":
        # an incomplete-word closer typed as ">/>", ">-/>" or "<->/</->".
        "malformed:ea_incomplete_word_closer",
        re.compile(r"<\.>([^<>]*?)(?:>-?/>|<->/</->)"),
        lambda match: match.expand(r"<.>\1</.>"),
    ),
    RegexCorrectionRule(
        # "<h> Diglossia <.>h</.> This is", "<h> CONCLUSIONS<.>h</.> In conclusion":
        # </h> typed as <.>h</.> (only after an open heading: in ICE-NZ <.>h</.> is a real
        # incomplete word).
        "malformed:ea_heading_closer",
        re.compile(r"(<h>[^<>]*?)<\.>h</\.>"),
        lambda match: match.expand(r"\1</h>"),
    ),
    RegexCorrectionRule(
        # ICE-EA w1a010t: "2: <h>HISTORICAL BACKGROUND OF SLAVE TRADE The slave trade was".
        "malformed:ea_w1a010t_heading_unclosed",
        re.compile(r"(<h>HISTORICAL BACKGROUND OF SLAVE TRADE)(?= The slave trade)"),
        lambda match: match.expand(r"\1</h>"),
    ),
    RegexCorrectionRule(
        # ICE-EA w1a010t: 'such as "<indig></indig>", "<indig><.>",</.> <indig></indig>"'.
        "malformed:ea_w1a010t_indig_unclosed",
        re.compile(r'<indig><\.>",</\.>'),
        '<indig></indig>",',
    ),
    RegexCorrectionRule(
        # ICE-EA w2a035t: "<foreign><.>Kreditaustalt</.> <.>fur</.> <.>Wiederaufban</.>
        # <foreign=EA-Foreign></foreign=EA-Foreign>": the closer typed as an empty span.
        "malformed:ea_w2a035t_foreign_unclosed",
        re.compile(r"(?<=Wiederaufban</\.>)<foreign=EA-Foreign></foreign=EA-Foreign>"),
        "</foreign>",
    ),
    RegexCorrectionRule(
        # ICE-EA s2b028t: "in which Berta <?/Koda> argues".
        "malformed:ea_uncertain_word_in_tag",
        re.compile(r"<\?/(\w+)>"),
        lambda match: match.expand(r"<?>\1</?>"),
    ),
    RegexCorrectionRule(
        # ICE-EA s1b007k: "I was using <O><O> so all the examples".
        "malformed:ea_empty_omission",
        re.compile(r"<O><O>"),
        "<O></O>",
    ),
    RegexCorrectionRule(
        # ICE-EA s1b050t "dimensions uh the <->the I'm saying", s1a023k "themselves in
        # that <->in that<.></.> story": a repeated word deleted, closer missing.
        "malformed:ea_repetition_deletion_unclosed",
        re.compile(r"(?<=uh the )<->the(?= I'm saying)|(?<=in that )<->in that<\.></\.>"),
        lambda match: "<->the</->" if match.group(0).endswith("the") else "<->in that</->",
    ),
]

# Rules that repair the shape of one tag ("</h", "< ? >", "okay/+>", "</h.>") without
# looking at the text around it. These run on the whole source file before the extractors
# split it (apply_file_corrections): the split into headings and paragraphs only
# recognises well-formed <h>/</h> and <p>, so "<bold> By KENNETH KO </bold> </h" (HK
# w2c006) used to make the heading run on to the next "</h>" several paragraphs later.
# They stay in the per-paragraph pass too, where they then find nothing left to fix
# (EA, GB and NIG are not split this way, so they only get the per-paragraph pass).
FILE_TAG_SHAPE_RULE_NAMES = {
    "label_typo:h_dot_close",
    "malformed:closer_lt_before_word",
    "malformed:closer_missing_lt",
    "malformed:closer_missing_gt",
    "malformed:symbol_closer_slash_last",
    "malformed:upper_case_tag_name",
}
FILE_TAG_SHAPE_RULES = [
    rule
    for rule in [*LABEL_TYPO_RULES, *SPACING_RULES]
    if rule.name.startswith("spacing:") or rule.name in FILE_TAG_SHAPE_RULE_NAMES
]

CLOSE_ORDER_RULES = [
    RegexCorrectionRule(
        "close_order:h_before_bold",
        re.compile(r"</h>\s+</bold>", re.IGNORECASE),
        "</bold> </h>",
    ),
    RegexCorrectionRule(
        "close_order:h_before_it",
        re.compile(r"</h>\s+</it>", re.IGNORECASE),
        "</it> </h>",
    ),
    RegexCorrectionRule(
        "close_order:h_before_ul",
        re.compile(r"</h>\s+</ul>", re.IGNORECASE),
        "</ul> </h>",
    ),
    RegexCorrectionRule(
        "close_order:broken_h_close_open_h_adjacency",
        re.compile(r"</h\s+<h>", re.IGNORECASE),
        "</h> <h>",
    ),
]

# A normative correction always has the shape <}> <-> said </-> <=> normalised </=> </}>
# (or <+> for an insertion). Typos inside it: an opener repeated instead of closed
# ("<-> seem <->", "<=> modern<=>"), the wrong closer ("<+> its </->", "<=> when </->"),
# a slash on the opener ("</+>I</+>"). When a group has exactly these five parts and no
# other correction tag inside either part, it is rebuilt in the canonical shape; the
# second part keeps its kind (<=> or <+>) from its opening tag.
_NO_CORRECTION_TAG = r"(?:(?!</?[-=+}]>).)*?"
NORMATIVE_GROUP_RE = re.compile(
    r"<}>(?P<s0>\s*)<->(?P<a>" + _NO_CORRECTION_TAG + r")(?P<c1></->|<->|</=>|</\+>)(?P<s1>\s*)"
    r"(?P<op><=>|<\+>|</\+>|</=>)(?P<b>" + _NO_CORRECTION_TAG + r")(?P<c2></=>|</\+>|<=>|<\+>|</->)(?P<s2>\s*)</}>",
    re.S,
)


def _rebuild_normative_group(match: re.Match[str]) -> str:
    kind = "+" if "+" in match.group("op") else "="
    return (
        f"<}}>{match.group('s0')}<->{match.group('a')}</->{match.group('s1')}"
        f"<{kind}>{match.group('b')}</{kind}>{match.group('s2')}</}}>"
    )


NORMATIVE_GROUP_RULE_NAME = "normative_group:rebuild_mistyped_tags"

WRAPPER_RECOVERY_RULE_NAME = "paired_wrapper:o_repeated_opener_to_closer"
WRAPPER_ALLOWLIST = {"o"}

# Tags that are often closed by repeating the opener: "<?> Well yeah <?>",
# "<&> Laughs <&>", "<it> et al <it>", "<quote> "It was very quiet." <quote>". Unlike
# <O> above, these are only repaired when that lowers the number of unmatched tags of that
# kind in the paragraph (unclosed openers plus closers with nothing open). In
# "<T> a <T> b </T>" (a really unclosed tag, then a proper pair) it would not -- the
# repair trades the unclosed opener for a stray closer -- so the paragraph is left as is.
# <X> is left out on purpose: ICE_Jamaica w2c006 opens <X> at the start of every paragraph
# of an all-extra-corpus subtext, so a repeated <X> is not always a closer.
BALANCED_WRAPPER_TAGS = (
    "?", "&", ".", "unclear", "quote", "it", "bold", "ul", "h", "w", "sp", "sb", "mention", "indig", "foreign", "fnr",
)
BALANCED_WRAPPER_RULE_PREFIX = "paired_wrapper:repeated_opener_to_closer:"
# The mirror image, a closer typed for an opener: "<?> having </?> seen </?> that </?>"
# (mostly ICE-Canada spoken). A closer with nothing open that is followed by another
# closer becomes an opener, again only if that lowers the number of unmatched tags. Limited to
# uncertain and incomplete words: for other tags a closer with nothing open is usually a
# real closer whose opener is in an earlier paragraph (quotes, headings), or whose opener
# the scan cannot see (<indig=Marathi>).
STRAY_CLOSER_TAGS = ("?", ".")
STRAY_CLOSER_RULE_PREFIX = "paired_wrapper:stray_closer_to_opener:"


# Typos that must be fixed in the whole source file, before it is split into headings and
# paragraphs: the split pairs each <h> with the next </h> anywhere in the file, so an
# unclosed heading takes every paragraph up to the next stray </h> (about 1,000 words in
# each of these two files) before the per-paragraph corrections above ever see it.
# Keyed by (source folder, file name); each entry is (rule name, exact source text,
# replacement), and the source text must occur exactly once in the file.
FILE_CORRECTIONS: dict[tuple[str, str], list[tuple[str, str, str]]] = {
    ("ICE_IND_Originals", "W2b-016.txt"): [
        # #2: unit 1 has "</bold> </h> <&> centred </&>"; here the </h> is missing.
        (
            "file:unclosed_heading",
            "<h> <bold> Importance of Motivation </bold> <&>",
            "<h> <bold> Importance of Motivation </bold> </h> <&>",
        ),
    ],
    ("ICE_IND_Originals", "W2a-027.txt"): [
        # #88: the other section headings close as "- - </h>".
        (
            "file:unclosed_heading",
            "<h> <it> Androgenic stimulation of epididymis </it> - -",
            "<h> <it> Androgenic stimulation of epididymis </it> - - </h>",
        ),
        # #99: opener and closer swapped around the "Discussion" heading.
        (
            "file:swapped_heading_tags",
            "</h> <bold> Discussion </bold> <h>",
            "<h> <bold> Discussion </bold> </h>",
        ),
    ],
    # A stray <&> with no comment and no closer, before a correction group: the spoken
    # words "you know we're" ended up in an editorial note.
    ("ICE_CAN_Originals", "S1A-033.TXT"): [
        (
            "file:stray_editorial_opener",
            "So <&> <}> <-> we're </-> <=> you know we're </=> </}>",
            "So <}> <-> we're </-> <=> you know we're </=> </}>",
        ),
    ],
    # Unclosed <&> comments that swallowed speech or text (logged as
    # manual_review:unclosed_editorialcomment_span until fixed).
    ("ICE_HK_Originals", "s1a-040.txt"): [
        # "<&> $A and $Z laugh <,> right </[4> <&> $A and $Z laugh </&>": "right" is speech.
        (
            "file:unclosed_editorial_comment",
            "$Z laugh <,> right </[4> <&>",
            "$Z laugh </&> <,> right </[4> <&>",
        ),
        # "<&> $A laughs <,> as if that was the date ...": the rest is speech.
        (
            "file:unclosed_editorial_comment",
            "$A laughs <,> as if that was the date",
            "$A laughs </&> <,> as if that was the date",
        ),
    ],
    ("ICE_HK_Originals", "s1a-011.txt"): [
        # The comment "$A and ... laugh" is split by unit 202's marker, so "laugh" came out
        # as a spoken word. Keep its words, as two notes on either side of the marker.
        (
            "file:unclosed_editorial_comment",
            "normal <&>\n\n<$A> and\n\n<ICE-HK:S1A-011#202:1:A>\nlaugh </&>",
            "normal <&> $A and </&>\n\n<$A>\n\n<ICE-HK:S1A-011#202:1:A>\n<&> laugh </&>",
        ),
    ],
    ("ICE_IND_Originals", "W2b-012.txt"): [
        # "<O> photograph of Book ... corner of column <&> therefore hard to master.": the
        # <&> was typed for </O>; the sentence belongs to the article.
        (
            "file:editorial_opener_for_omission_closer",
            "corner of column <&> therefore hard to",
            "corner of column </O> therefore hard to",
        ),
    ],
    # A second <h> typed for </h> at the end of a one-line heading.
    ("ICE_IND_Originals", "W2d-007.txt"): [
        (
            "file:heading_opener_as_closer",
            "<h> DIPLOMA IN MERCANTILE LAW <h>",
            "<h> DIPLOMA IN MERCANTILE LAW </h>",
        ),
    ],
    ("ICE_IRE_Originals", "W2A-039 Case-based reasoning.txt"): [
        (
            "file:heading_opener_as_closer",
            "2 Problem Solving Complexity and CBR </bold> <h>",
            "2 Problem Solving Complexity and CBR </bold> </h>",
        ),
    ],
    ("ICE_IRE_Originals", "W2B-037 Groundwater - Ecology.txt"): [
        (
            "file:heading_opener_as_closer",
            "A MAJOR POTENTIAL FOR DEVELOPMENT </bold> <h>",
            "A MAJOR POTENTIAL FOR DEVELOPMENT </bold> </h>",
        ),
    ],
    ("ICE_IRE_Originals", "W2D-011 Ulster leisure.txt"): [
        (
            "file:heading_opener_as_closer",
            "HOUSEHOLD BORES </bold> <h>",
            "HOUSEHOLD BORES </bold> </h>",
        ),
    ],
    ("ICE_CAN_Originals", "W1B-020.TXT"): [
        # A stray </}> before the group and <-> for </->: the group ran on to the end of
        # the paragraph as a <choice> without <reg> (the only file invalid against the
        # RNG). The writer repeated "will be"; <=> content is ordinary text anyway.
        (
            "file:broken_normative_group",
            "There <=> will be </=> </}> a church message <}> <-> will be <->",
            "There will be a church message <}> <-> will be </-> </}>",
        ),
    ],
    ("ICE_GB_Originals", "icegb_spoken.txt"): [
        # A comma for the colon before the subtext number: the GB splitter read the
        # subtext as "Z", made a second one-unit text of it, and both were written to
        # s1a081_1.xml (the real text overwrote it, and the file was counted twice).
        (
            "file:anchor_comma_for_colon",
            "<ICE-GB:S1A-081 #X133,1:Z>",
            "<ICE-GB:S1A-081 #X133:1:Z>",
        ),
    ],
    # Broken tags listed in entscheidung_ice-tags.xlsx (rows <0>, <130>, <1>/<2>/<3>, <90>,
    # <7>, <>, <sb3>). Unfixed, each one stayed in the text as e.g. "&lt;130&gt;".
    #
    # Overlap tags with the "[" or "{" missing: "<[2> right </2>". They become proper
    # overlap tags, which the pipeline then removes like all the others.
    **{
        (folder, name): [("file:overlap_tag_missing_bracket", old, new) for old, new in fixes]
        for (folder, name), fixes in {
            ("ICE_CAN_Originals", "S1A-001.TXT"): [("and they're </3> not", "and they're </[3> not")],
            ("ICE_CAN_Originals", "S1A-029.TXT"): [("except rusting </2>", "except rusting </[2>")],
            ("ICE_HK_Originals", "S1B-037.txt"): [("<[3> Uhm uhm </3>", "<[3> Uhm uhm </[3>")],
            ("ICE_HK_Originals", "s1a-044.txt"): [("graduate <1> <[1>", "graduate <{1> <[1>")],
            ("ICE_HK_Originals", "s1a-045.txt"): [("<[3> <,> uhm </3>", "<[3> <,> uhm </[3>")],
            ("ICE_HK_Originals", "s1a-049.txt"): [("<[3> Uhm </3>", "<[3> Uhm </[3>")],
            ("ICE_HK_Originals", "s1a-065.txt"): [("<3> <,> </[3>", "<[3> <,> </[3>")],
            ("ICE_HK_Originals", "s1a-070.txt"): [("<[1> I see </1>", "<[1> I see </[1>")],
            ("ICE_IRE_Originals", "S1A-005 Masons.txt"): [("<[4> Uh-huh </4>", "<[4> Uh-huh </[4>")],
            ("ICE_IRE_Originals", "S1A-007 Girls' chat 2.txt"): [("cos I 'd really </1> been", "cos I 'd really </[1> been")],
            ("ICE_IRE_Originals", "S1A-017 Corps Ball.txt"): [
                ("<{2> <2> at least", "<{2> <[2> at least"),
                ("<[1> You 're </1>", "<[1> You 're </[1>"),
                ("<[1> What concert </1>", "<[1> What concert </[1>"),
                ("What concert 's this </2>", "What concert 's this </[2>"),
            ],
            ("ICE_IRE_Originals", "S1A-035 Houses.txt"): [("pick it in the morning </1>", "pick it in the morning </[1>")],
            ("ICE_IRE_Originals", "S1A-037 Dirtiness.txt"): [
                ("<[4> bar </4>", "<[4> bar </[4>"),
                ("<4> Aye <,> uh-huh </4>", "<[4> Aye <,> uh-huh </[4>"),
            ],
            ("ICE_IRE_Originals", "S1A-090 Designer clothes.txt"): [("<[1> they too </1>", "<[1> they too </[1>")],
            ("ICE_IRE_Originals", "S1B-024 Trade unions.txt"): [("<[2> That 's right </2>", "<[2> That 's right </[2>")],
            ("ICE_IRE_Originals", "S1B-037 Midnight Court 2.txt"): [("<[2> on </2>", "<[2> on </[2>")],
            ("ICE_JA_Originals", "S1A-020.TXT"): [("<[13> Mhm</13>", "<[13> Mhm</[13>")],
            ("ICE_JA_Originals", "S1A-042.TXT"): [("<[39> Mhm</39>", "<[39> Mhm</[39>")],
            ("ICE_JA_Originals", "S1B-015.TXT"): [
                ("the criteria</?></2>", "the criteria</?></[2>"),
                ("I thought</?></2>", "I thought</?></[2>"),
            ],
            ("ICE_JA_Originals", "S1B-032.TXT"): [("<[2> Mhm</2>", "<[2> Mhm</[2>")],
            # The opener here is a malformed anchor, "<ICE-JA:S1B-038:3>", for "<[3>".
            ("ICE_JA_Originals", "S1B-038.TXT"): [("God<{3><ICE-JA:S1B-038:3><,></3>", "God<{3><[3><,></[3>")],
            ("ICE_JA_Originals", "S1B-041.TXT"): [
                ("<[2> Yeah</2>", "<[2> Yeah</[2>"),
                ("<[1> Hm</1>", "<[1> Hm</[1>"),
            ],
            ("ICE_JA_Originals", "S1B-046.TXT"): [
                ("<[9><,></9>", "<[9><,></[9>"),
                ("I get you</[7></7>", "I get you</[7></{7>"),
            ],
            ("ICE_JA_Originals", "S1B-049.TXT"): [("<[2> Aha</2>", "<[2> Aha</[2>")],
            ("ICE_PHI_Originals", "S1A-030.txt"): [("<[2> right </2>", "<[2> right </[2>")],
            ("ICE_PHI_Originals", "S1B-076.TXT"): [("<,> </1> unlike", "<,> </[1> unlike")],
        }.items()
    },
    # "<0>" typed for "<O>" (untranscribed).
    ("ICE_CAN_Originals", "W1A-020.TXT"): [
        ("file:zero_for_o", "<p> <0> rest of paragraph <0>", "<p> <O> rest of paragraph </O>"),
    ],
    ("ICE_HK_Originals", "w2a-022.txt"): [
        ("file:zero_for_o", "provides <0> 2-graphs </0>", "provides <O> 2-graphs </O>"),
    ],
    ("ICE_PHI_Originals", "S2A-025.txt"): [
        ("file:zero_for_o", "<0> laughter </0>", "<O> laughter </O>"),
    ],
    # Here "<0>" was typed for "<indig>": it is closed by </indig> and "gwaan dou" is the
    # Cantonese the comment after it translates.
    ("ICE_HK_Originals", "s1a-005.txt"): [
        ("file:zero_for_indig", "<$A> <0> gwaan dou </indig>", "<$A> <indig> gwaan dou </indig>"),
    ],
    # Stray numbers in angle brackets (not overlap tags): removed.
    ("ICE_CAN_Originals", "W1B-006.TXT"): [
        ("file:stray_number_tag", "<p> <3> We sent a box", "<p> We sent a box"),
    ],
    ("ICE_IND_Originals", "W2b-036.txt"): [
        ("file:stray_number_tag", "back. <3> Ithis process", "back. Ithis process"),
    ],
    ("ICE_IND_Originals", "W2d-003.txt"): [
        ("file:stray_number_tag", "<O> <7> page </&> 271 </O>", "<O> page 271 </O>"),
        ("file:stray_number_tag", "Delhi. </p> <3> <h>", "Delhi. </p> <h>"),
    ],
    ("ICE_PHI_Originals", "S1B-001.txt"): [
        ("file:stray_number_tag", "marks the gender <130> In the same", "marks the gender In the same"),
    ],
    ("ICE_PHI_Originals", "S1B-018.txt"): [
        ("file:stray_number_tag", "<$A> <90> Alright so light", "<$A> Alright so light"),
    ],
    # Empty "<>" tags, fixed as decided in the sheet.
    ("ICE_PHI_Originals", "S2A-019.txt"): [
        ("file:empty_tag", "at an <> efficien </> efficiency", "at an <.> efficien </.> efficiency"),
    ],
    ("ICE_IRE_Originals", "S1B-077 Flatfinders.txt"): [
        ("file:empty_tag", "She 's <> you know", "She 's you know"),
    ],
    ("ICE_IRE_Originals", "W1B-006 Medical student.txt"): [
        ("file:empty_tag", "wear off. <> #> By the next", "wear off. <#> By the next"),
    ],
    ("ICE_IRE_Originals", "W1B-014 Aran Islands.txt"): [
        ("file:empty_tag", "<> <#> I know what you mean", "<#> I know what you mean"),
    ],
    ("ICE_IRE_Originals", "W2F-019 Bridie's Wedding.txt"): [
        ("file:empty_tag", "scrubbed face. <> The tray", "scrubbed face. <#> The tray"),
    ],
    ("ICE_JA_Originals", "W1B-014.TXT"): [
        # The tag-shape rules have already made "</.<>" into "</.><>" by now.
        ("file:empty_tag", "cum</.><></->", "cum</.></->"),
    ],
    ("ICE_HK_Originals", "S1A-027.txt"): [
        ("file:empty_tag", "<?> re <> uh refuse her", "<?> re </?> uh refuse her"),
    ],
    ("ICE_HK_Originals", "s2b-021.txt"): [
        ("file:empty_tag", "headed by the professional <,<>", "headed by the professional <,>"),
    ],
    ("ICE_SIN_Originals", "S1A-035.TXT"): [
        ("file:empty_tag", "back in NUS <> Are you", "back in NUS Are you"),
    ],
    ("ICE_SIN_Originals", "S1A-087.TXT"): [
        ("file:empty_tag", "Sound effect </[> <> / { >", "Sound effect </[> </{>"),
    ],
    ("ICE_SIN_Originals", "W2A-040.TXT"): [
        # Source "</h  <>"; the tag-shape rules have already closed the "</h" by now.
        ("file:empty_tag", "4. Results and discussion </h>  <>", "4. Results and discussion </h>"),
    ],
    # "<sb3>" for "<sb> 3": the subscript 3 was lost.
    ("ICE_JA_Originals", "W2A-026.TXT"): [
        ("file:subscript_number_in_tag", "<it> k </it> <sb3>\n\n</sb>", "<it> k </it> <sb> 3 </sb>"),
    ],
    # "<{> <[  <w> > we're": the ">" of "<[>" slipped past "<w>".
    ("ICE_IND_Originals", "S1a-094.txt"): [
        ("file:overlap_tag_split", "<[  <w> > we're", "<[> <w> we're"),
    ],
}


def apply_file_corrections(
    text: str, source_path: str, canonical_file_id: str, tracker: SourceCorrectionTracker | None = None
) -> str:
    """Fix the whole source file before extraction: first the tag-shape rules (every file),
    then the exact-string FILE_CORRECTIONS for this file."""
    if tracker is not None:
        tracker.set_context(source_path, canonical_file_id)
    text = apply_regex_rules(text, FILE_TAG_SHAPE_RULES, tracker)
    return apply_exact_file_corrections(text, source_path, tracker)


def apply_exact_file_corrections(text: str, source_path: str, tracker: SourceCorrectionTracker | None = None) -> str:
    """Only the exact-string FILE_CORRECTIONS for this file (no tag-shape rules). Used on
    its own for the GB master files, whose markup the tag-shape rules were not checked
    against. The caller sets the tracker context."""
    path_parts = source_path.replace("\\", "/").split("/")
    key = (path_parts[-2] if len(path_parts) > 1 else "", path_parts[-1])
    for rule_name, old, new in FILE_CORRECTIONS.get(key, []):
        # Source text reaches this point with "\n" line endings only (see decoding.py).
        count = text.count(old)
        if count != 1:
            # Another release or copy of the corpus may not contain this typo (or contain
            # it differently): skip the correction instead of stopping the whole run.
            print(
                f"WARNING: file correction {rule_name} for {key[0]}/{key[1]} skipped: "
                f"expected {old!r} exactly once, found it {count} times",
                file=sys.stderr,
            )
            continue
        start = text.index(old)
        end = start + len(old)
        if tracker is not None:
            tracker.record(rule_name, text, start, end, new)
        text = text[:start] + new + text[end:]
    return text


def apply_source_corrections(text: str, tracker: SourceCorrectionTracker | None = None) -> str:
    current = text
    current = fix_known_label_typos(current, tracker)
    current = fix_known_spacing_inside_tags(current, tracker)
    current = fix_known_close_order_cases(current, tracker)
    current = fix_known_wrapper_closer_typos(current, tracker)
    current = fix_swapped_simple_closers(current, tracker)
    current = fix_normative_groups(current, tracker)
    current = fix_balanced_repeated_openers(current, tracker)
    return current


def fix_known_label_typos(text: str, tracker: SourceCorrectionTracker | None = None) -> str:
    return apply_regex_rules(text, LABEL_TYPO_RULES, tracker)


def fix_known_spacing_inside_tags(text: str, tracker: SourceCorrectionTracker | None = None) -> str:
    return apply_regex_rules(text, SPACING_RULES, tracker)


def fix_known_close_order_cases(text: str, tracker: SourceCorrectionTracker | None = None) -> str:
    return apply_regex_rules(text, CLOSE_ORDER_RULES, tracker)


def fix_known_wrapper_closer_typos(text: str, tracker: SourceCorrectionTracker | None = None) -> str:
    corrected: list[str] = []
    open_wrappers: list[WrapperState] = []
    last = 0
    for match in TAG_RE.finditer(text):
        literal = text[last:match.start()]
        corrected.append(literal)
        if literal.strip():
            for state in open_wrappers:
                state.saw_material = True

        token = match.group(0)
        open_match = RAW_OPEN_RE.match(token)
        close_match = RAW_CLOSE_RE.match(token)
        replacement = token
        if open_match and open_match.group("tag").lower() in WRAPPER_ALLOWLIST:
            # Only recover repeated raw wrapper openers for a reviewed allowlist.
            normalized_tag = open_match.group("tag").lower()
            active = next((state for state in reversed(open_wrappers) if state.tag == normalized_tag), None)
            if active is not None and active.saw_material:
                replacement = f"</{open_match.group('tag')}>"
                if tracker is not None:
                    tracker.record(WRAPPER_RECOVERY_RULE_NAME, text, match.start(), match.end(), replacement)
                remove_last_matching_wrapper(normalized_tag, open_wrappers)
            else:
                open_wrappers.append(WrapperState(tag=normalized_tag))
        elif close_match and close_match.group("tag").lower() in WRAPPER_ALLOWLIST:
            remove_last_matching_wrapper(close_match.group("tag").lower(), open_wrappers)
        elif open_wrappers and not ANCHOR_OR_MARKER_RE.match(token):
            for state in open_wrappers:
                state.saw_material = True

        corrected.append(replacement)
        last = match.end()

    corrected.append(text[last:])
    return "".join(corrected)


# "<&> Recording fast-forwards </O>", "<O> carbon copy; hence not on letterhead </&>"
# (ICE_HK spoken, ICE_India written): an editorial comment or omission closed by the
# other one's closer. Repaired only when both tags then balance in the paragraph; in
# "<O> page </&> 18 </O>" the </&> is a lost <&>...</&> inside the <O>, and is left.
SWAPPED_CLOSER_RES = (
    ("&", "O", re.compile(r"<&>([^<>]*)</O>")),
    ("O", "&", re.compile(r"<O>([^<>]*)</&>")),
)
SWAPPED_CLOSER_RULE_PREFIX = "swapped_closer:"


def fix_swapped_simple_closers(text: str, tracker: SourceCorrectionTracker | None = None) -> str:
    for tag, wrong, pattern in SWAPPED_CLOSER_RES:
        matches = list(pattern.finditer(text))
        if not matches:
            continue
        repaired = pattern.sub(lambda match: f"<{tag}>{match.group(1)}</{tag}>", text)
        if not all(is_balanced(repaired, f"<{t}>", f"</{t}>") for t in (tag, wrong)):
            continue
        if tracker is not None:
            for match in matches:
                tracker.record(SWAPPED_CLOSER_RULE_PREFIX + f"{tag}_closed_by_{wrong}", text, match.start(), match.end(), f"<{tag}>{match.group(1)}</{tag}>")
        text = repaired
    return text


def fix_normative_groups(text: str, tracker: SourceCorrectionTracker | None = None) -> str:
    def repl(match: re.Match[str]) -> str:
        rebuilt = _rebuild_normative_group(match)
        if tracker is not None and rebuilt != match.group(0):
            tracker.record(NORMATIVE_GROUP_RULE_NAME, text, match.start(), match.end(), rebuilt)
        return rebuilt

    return NORMATIVE_GROUP_RE.sub(repl, text)


def fix_balanced_repeated_openers(text: str, tracker: SourceCorrectionTracker | None = None) -> str:
    for tag in BALANCED_WRAPPER_TAGS:
        opener, closer = f"<{tag}>", f"</{tag}>"
        if text.count(opener) < 2:
            continue
        positions = repeated_opener_positions(text, opener, closer)
        if not positions:
            continue
        repaired = text
        for start in reversed(positions):
            repaired = repaired[:start] + closer + repaired[start + len(opener):]
        if unmatched_count(repaired, opener, closer) >= unmatched_count(text, opener, closer):
            continue
        if tracker is not None:
            for start in positions:
                tracker.record(BALANCED_WRAPPER_RULE_PREFIX + tag, text, start, start + len(opener), closer)
        text = repaired
    for tag in STRAY_CLOSER_TAGS:
        opener, closer = f"<{tag}>", f"</{tag}>"
        if text.count(closer) < 2:
            continue
        positions = stray_closer_positions(text, opener, closer)
        if not positions:
            continue
        repaired = text
        for start in reversed(positions):
            repaired = repaired[:start] + opener + repaired[start + len(closer):]
        if unmatched_count(repaired, opener, closer) >= unmatched_count(text, opener, closer):
            continue
        if tracker is not None:
            for start in positions:
                tracker.record(STRAY_CLOSER_RULE_PREFIX + tag, text, start, start + len(closer), opener)
        text = repaired
    return text


def stray_closer_positions(text: str, opener: str, closer: str) -> list[int]:
    """Start offsets of closers with nothing open that are followed (after material) by another closer."""
    positions: list[int] = []
    depth = 0
    stray: tuple[int, int] | None = None
    for match in TAG_RE.finditer(text):
        token = match.group(0)
        if token == opener:
            depth += 1
            stray = None
        elif token == closer:
            if depth > 0:
                depth -= 1
            elif stray is not None and has_material(text[stray[1]:match.start()]):
                positions.append(stray[0])
                stray = None
            else:
                stray = (match.start(), match.end())
    return positions


def repeated_opener_positions(text: str, opener: str, closer: str) -> list[int]:
    """Start offsets of openers that repeat an opener still open, with material between."""
    positions: list[int] = []
    open_since: int | None = None
    for match in TAG_RE.finditer(text):
        token = match.group(0)
        if token == opener:
            if open_since is not None and has_material(text[open_since:match.start()]):
                positions.append(match.start())
                open_since = None
            elif open_since is None:
                open_since = match.end()
        elif token == closer:
            open_since = None
    return positions


def has_material(segment: str) -> bool:
    return bool(TAG_RE.sub(lambda m: "" if ANCHOR_OR_MARKER_RE.match(m.group(0)) else "x", segment).strip())


def unmatched_count(text: str, opener: str, closer: str) -> int:
    """Closers with nothing open plus openers never closed, for one tag."""
    depth = 0
    stray = 0
    for match in TAG_RE.finditer(text):
        if match.group(0) == opener:
            depth += 1
        elif match.group(0) == closer:
            if depth:
                depth -= 1
            else:
                stray += 1
    return depth + stray


def is_balanced(text: str, opener: str, closer: str) -> bool:
    depth = 0
    for match in TAG_RE.finditer(text):
        if match.group(0) == opener:
            depth += 1
        elif match.group(0) == closer:
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def apply_regex_rules(
    text: str,
    rules: list[RegexCorrectionRule],
    tracker: SourceCorrectionTracker | None = None,
) -> str:
    current = text
    for rule in rules:
        current = apply_regex_rule(current, rule, tracker)
    return current


def apply_regex_rule(
    text: str,
    rule: RegexCorrectionRule,
    tracker: SourceCorrectionTracker | None = None,
) -> str:
    def repl(match: re.Match[str]) -> str:
        replacement = rule.replacement(match) if callable(rule.replacement) else rule.replacement
        if tracker is not None:
            tracker.record(rule.name, text, match.start(), match.end(), replacement)
        return replacement

    return rule.pattern.sub(repl, text)


def remove_last_matching_wrapper(tag: str, open_wrappers: list[WrapperState]) -> None:
    for index in range(len(open_wrappers) - 1, -1, -1):
        if open_wrappers[index].tag == tag:
            del open_wrappers[index]
            return


def context_snippet(text: str, start: int, end: int, width: int = 80) -> str:
    left = max(0, start - width)
    right = min(len(text), end + width)
    return re.sub(r"\s+", " ", text[left:right]).strip()


SOURCE_EMENDATION_COLUMNS = [
    "SourcePath",
    "CanonicalFileId",
    "RuleName",
    "RuleCategory",
    "SourceTextCorrectionApplied",
    "StructuralBoundaryProtectionApplied",
    "OutputTransformationApplied",
    "ManualReviewRequired",
    "ReviewerStatus",
    "Confidence",
    "RawSnippet",
    "InterpretedCorrection",
    "OutputImpact",
    "Notes",
]


def emendation_log_rows(rows: list[dict[str, str]], relative_path) -> list[dict[str, str]]:
    """Rows for source_emendation_log.csv: every column filled, paths relative to the project."""
    output = []
    for row in rows:
        normalized = {column: row.get(column, "") for column in SOURCE_EMENDATION_COLUMNS}
        normalized["SourcePath"] = relative_path(normalized["SourcePath"])
        normalized["RuleCategory"] = normalized["RuleCategory"] or category_from_rule(normalized["RuleName"])
        normalized["SourceTextCorrectionApplied"] = normalized["SourceTextCorrectionApplied"] or boolstr(row.get("CorrectionApplied", "") == "true")
        normalized["StructuralBoundaryProtectionApplied"] = normalized["StructuralBoundaryProtectionApplied"] or boolstr(normalized["RuleName"].startswith("boundary_interaction:forced_"))
        normalized["OutputTransformationApplied"] = normalized["OutputTransformationApplied"] or boolstr(normalized["SourceTextCorrectionApplied"] == "true" or normalized["StructuralBoundaryProtectionApplied"] == "true")
        normalized["ManualReviewRequired"] = normalized["ManualReviewRequired"] or boolstr(normalized["ReviewerStatus"] == "manual_review_required")
        output.append(normalized)
    return sorted(output, key=lambda row: (row["SourcePath"], row["CanonicalFileId"], row["RuleName"], row["RawSnippet"]))


def category_from_rule(rule_name: str) -> str:
    if rule_name.startswith("boundary_interaction:"):
        return "boundary_annotation_interaction"
    if "editorialcomment" in rule_name:
        return "malformed_editorial_comment"
    if rule_name.startswith("residual_cleanup:"):
        return "residual_marker_cleanup"
    if rule_name.startswith("manual_review:"):
        return "manual_review_required"
    return "inherited_source_correction"


def boolstr(value: bool) -> str:
    return "true" if value else "false"
