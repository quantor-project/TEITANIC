# Technical Reference

This document describes the output format of the TEITANIC pipeline and how the code is
organised. For installing and running the pipeline, see the [README](../README.md).

## Output Format

Each output file is one ICE text (or one subtext, where a source file holds several), as a
self-contained TEI P5 document that validates against [`schema/tei_minimal.rng`](../schema/tei_minimal.rng)
(generated from [`schema/tei_minimal_final.odd`](../schema/tei_minimal_final.odd)):

```xml
<TEI xmlns="http://www.tei-c.org/ns/1.0">
  <teiHeader>
    <fileDesc>
      <titleStmt><title>ice_canada_written w1b006 subtext 1</title></titleStmt>
      <publicationStmt><p>Cleaned release output from the TEITANIC pipeline.</p></publicationStmt>
      <sourceDesc><p>Source file: DATA/ICE-corpus/ICE_CAN_Originals/W1B-006.TXT, subtext 1</p></sourceDesc>
    </fileDesc>
  </teiHeader>
  <text xml:id="ice_canada_w1b006_t1">
    <body>
      <div>
        <head><s xml:id="ice_canada_w1b006_t1_s1">Dear <supplied reason="pseudonymization">Cindy</supplied> ,</s></head>
        <p xml:id="ice_canada_w1b006_t1_p1">
          <s xml:id="ice_canada_w1b006_t1_s2">We finally had a huge rainstorm Friday …</s>
        </p>
      </div>
    </body>
  </text>
</TEI>
```

Spoken texts usually have `<s>` elements directly in `<body>`; written texts have
`<p>` (and `<div>`/`<head>` where the source marks headings).

ID policy:

```text
text id:      ice_canada_s1a001_t1
paragraph id: ice_canada_s1a001_t1_p1
sentence id:  ice_canada_s1a001_t1_s1      (written)
              ice_canada_s1a001_t1_s1_a    (spoken: speaker A)
```

Sentence IDs are scoped to the text. They do not include paragraph numbers. In spoken
texts the ID ends in the speaker, lower case: the speaker field of the unit's anchor
(`<ICE-CAN:S1A-001#1:1:A>`), or where it has none the source's `<$A>` marker (Ireland:
`<S1A-001$A>`; ICE-EA: the row's speaker column). Only letters are kept (`B?` → `b`,
`Z2` → `z`). Units whose source names no speaker (`<$?>`), and all of ICE-Nigeria, have
no suffix. The `<$A>` markers themselves are not kept.

## Corpus Text and Annotation

Every word in the XML is a text node. Whether it is corpus text depends on the element it
is in. To get the running corpus text (what was actually said or written), skip the
content of these elements:

| Element | Holds | Source markup |
|---|---|---|
| `<surplus reason="extra-corpus">` | extra-corpus text, kept for context but not part of the sample | `<X> … </X>` |
| `<reg>` inside `<choice>` | the normalised alternative to the `<orig>` beside it | `<+> … </+>` |
| `<desc>` inside `<gap>`/`<figure>`/`<table>` | a description of omitted material | `<O> … </O>` |
| `<note type="editorial">` | a comment by the corpus compilers, e.g. "American speaker" | `<&> … </&>` |

Other `<note>` elements (footnotes, and `<note place="margin">`) are the author's own
text and belong to the corpus text. A footnote reference (`<fnr> <sp> 1 </sp> </fnr>`)
becomes `<ref n="1"/>`, with the number in the attribute, so it is not text.

Changed names (`<@> … </@>`) become `<supplied reason="pseudonymization">`; an empty one
(a name removed with no pseudonym) is kept as an empty element. A discontinuous word
(`<(> o' bloody clock </(> <)> bloody o'clock </)>`) keeps only the form as written or
said, as plain text; the normalised form is dropped. `<roman>`, `<tf>` and `<typeface>`
become `<hi rend="typeface">`.

Normative corrections (`<}> … </}>`) become `<choice>`. In the source, `<->` marks words
that were said or written but that a normalised version leaves out, `<+>` marks words the
compilers added that were never said or written, and `<=>` marks words that were said and
are kept in the normalised version (what the speaker went on to say after a repetition or
false start). So `<->` becomes `<orig>`, `<+>` becomes `<reg>`, and `<=>` becomes ordinary
text after the `<choice>`:

```text
source:  <}> <-> gonna </-> <+> going to </+> </}>
output:  <choice><orig>gonna</orig><reg>going to</reg></choice>

source:  <}> <-> I'd like to know </-> <=> I'd like to learn how to do that </=> </}>
output:  <choice><orig>I'd like to know</orig><reg/></choice> I'd like to learn how to do that
```

Reading `<orig>` and skipping `<reg>` gives what was said ("gonna"; "I'd like to know I'd
like to learn how to do that"); reading `<reg>` instead of `<orig>` gives the normalised
version ("going to"; "I'd like to learn how to do that"). A `<->` on its own has an empty
`<reg/>`, a `<+>` on its own an empty `<orig/>` (`<+> a </+>` ->
`<choice><orig/><reg>a</reg></choice>`). Never read both children of a `<choice>`. Overlap
markup (`<{> … </{>`, `<[> … </[>`) is a different tag and is removed; its words stay.

## Source-Boundary Rules

The pipeline treats ICE source-boundary markers as structural sentence/text-unit boundaries. These source markers are consumed by the pipeline and are not preserved as literal text in the final XML.

### ICE Unit Anchors

Examples:

```text
<ICE-CAN:S2A-035#1:1>
<ICE-CAN:S2A-035#109:2:A>
<ICE-SIN:S2B-005#2:1>
<ICE-SIN:S2B-005#78:2:B>
```

These are source sentence/text-unit boundaries. The speaker suffix is optional metadata; it is not required for boundary recognition.

### Hash Boundaries

Examples:

```text
<#>
<#1:1:A>
<#2:1>
```

These are source sentence/text-unit boundaries. They generate writer-created `<s>` elements. They do not automatically create new paragraphs.

### Written Blocks with Internal Anchors

Written source blocks such as `<p>` and `<h>` may contain multiple ICE anchors. The pipeline preserves the written block structure while generating multiple `<s>` elements inside the target block when source anchors indicate multiple sentence/text units.

Example source pattern:

```xml
<p><ICE-CAN:W1A-001#1:1>Sentence one <ICE-CAN:W1A-001#2:1>Sentence two</p>
```

Target pattern:

```xml
<p xml:id="..._p1">
  <s xml:id="..._s1">Sentence one</s>
  <s xml:id="..._s2">Sentence two</s>
</p>
```

## Word and Sentence Count Policy

Original sentence counts are based on source-boundary markers:

```text
OriginalSentenceCount = SourceBoundaryCountByPolicy
```

Cleaned sentence counts are based on final XML `<s>` elements.

Word counts use a shared lexical-token policy for original and cleaned text. Cleaned counts include text nodes and selected content-bearing attributes such as uncertain transcription, unclear text, and incomplete text. The content of `<reg>` (normalised forms), `<desc>` (descriptions of omitted material) and `<note type="editorial">` (compilers' comments) is not counted as corpus words; it is reported separately as `AuxUntranscribedWordCount`. Metadata attributes such as IDs, language codes, and footnote numbers are not counted as lexical words. Original counts include all source text, including the compilers' added forms in `<+>` and the editorial comments in `<&>`.

## Code Layout

```text
scripts/
  run_pipeline.py          main entry point: finds the source files, runs the extractor for
                           each corpus part, builds the XML, writes validation and statistics
  tag_overlap_analysis.py  optional standalone analysis of which tags co-occur (plots)
  extractors/              corpus-specific readers for the source formats
  families/                conversion of ICE tag families into TEI
  rules/                   rule-table loading and tag dispatch
  shared/                  shared infrastructure (see below)
config/                    rule tables and settings
schema/                    TEI schema (RelaxNG + ODD source)
```

### `config/`

| File | Role |
|---|---|
| `ice_tags_rule_schema.csv` | Main source-label transformation rules. |
| `tags.csv` | Additional tag inventory and fallback decisions. |
| `allowed_output_vocabulary.csv` | The XML elements expected in the output; used by validation. |
| `corpus_colors.json` | Component colours and order for the plots. |

### `scripts/extractors/`

| File | Role |
|---|---|
| `shared_spoken.py` | Spoken files of Canada, Hong Kong, India, New Zealand, Philippines and Singapore. |
| `shared_written.py` | Written files using ICE anchors and written blocks. |
| `gb_splitter.py` | The two ICE-GB master files. |
| `ea.py` | The ICE East Africa master file. |
| `nig.py` | ICE Nigeria (spoken `.txt`, written `.xml`). |
| `ireland_spoken.py`, `ireland_written.py` | ICE Ireland. |
| `jamaica_spoken.py`, `jamaica_written.py` | ICE Jamaica. |
| `common.py` | Shared extraction regexes and helpers. |

### `scripts/families/`

| File | Role |
|---|---|
| `entities.py` | Standard and ICE-specific entity decoding. |
| `editorial_comment.py` | Editorial comments. |
| `foreign.py` | Foreign and indigenous language spans. |
| `metadata.py` | Metadata markers. |
| `repair_normalization.py` | Repairs, deletions, normative corrections, incomplete words. |
| `uncertainty.py` | Unclear and uncertain transcription. |
| `untranscribed.py` | Untranscribed and non-lexical material. |
| `tei_retarget.py` | Final mapping of the intermediate elements to TEI. |

### `scripts/rules/`

| File | Role |
|---|---|
| `load_rule_schema.py` | Loads the CSV rule tables. |
| `family_dispatch.py` | Routes each source tag to its handler or rule-table action. |

### `scripts/shared/`

| File | Role |
|---|---|
| `models.py` | Core data classes. |
| `decoding.py` | Reading source files with fallback encodings. |
| `file_discovery.py` | The corpus parts, their source folders and file discovery. |
| `id_policy.py` | Canonical ICE file IDs and XML ID construction. |
| `source_boundaries.py` | Recognition of source unit boundaries (ICE anchors, `<#>`). |
| `source_corrections.py` | Corrections of typos in the sources, applied before conversion, and their log. |
| `xml_build.py` | Paragraph cleaning, token processing and boundary events. |
| `sentence_writer.py` | Writes the TEI tree and generates the IDs. |
| `inspection.py` | Label and entity inventories. |
| `audit.py`, `validation.py` | Output validation. |
| `stats.py`, `source_boundary_stats.py` | Counts, comparison tables and plots. |

## Generated Output

Everything the pipeline writes goes to `output/`, which is deleted and rewritten on every run:

| Folder | Content |
|---|---|
| `output/result/` | The TEI files, `<Component>/<Spoken|Written>/<file>.xml`. |
| `output/validation/` | One JSON validation report per corpus part (well-formedness, IDs, allowed vocabulary, leftover markup). |
| `output/stats/` | Count tables, logs, `release_checks.json` and `plots/`. |

Do not edit the generated XML by hand: change the rules or scripts and run the pipeline again.
