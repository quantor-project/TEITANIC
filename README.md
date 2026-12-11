# TEITANIC: ICE Cleaning Pipeline: User Guide

This pipeline converts the original text files of the **International Corpus of English
(ICE)** into clean, uniform **TEI XML**. It reads the source files, standardises the
many different markup conventions of the ICE components, and writes one XML file per
text, plus statistics and validation reports.

For now, it covers eleven ICE components, each with a spoken and a written part:

Canada, East Africa (Kenya + Tanzania), Great Britain, Hong Kong, India, Ireland,
Jamaica, New Zealand, Nigeria, Philippines, Singapore.

This file explains how to set up the data and run the pipeline. For the output format
(which tag becomes what, ID rules, counting rules) and the code layout, see
[`docs/technical_reference.md`](docs/technical_reference.md).

---

## 1. What you need

- **Python 3.12** (tested with 3.12.2)
- The Python packages in [`requirements.txt`](requirements.txt): `lxml`,
  `matplotlib`, `numpy`
- The **original ICE files**. They are licensed and are not part of this repository. You
  have to get them from the corpus distributors and place them as described in step 3.

## 2. Install

From the repository folder:

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

(With conda: `conda create -n teitanic python=3.12`, then `conda activate teitanic`
and the same `pip install` line.)

## 3. Put the original data in place

The pipeline looks for the source files in **`DATA/ICE-corpus/`**, one folder per
component. The folder names must be exactly as below. Inside them, keep the files as
they came from the distributor: **do not rename, re-encode or edit them.** Typos in the
sources are fixed by the pipeline itself (see section 7), and it checks that the source
files are unchanged after each run.

```text
TEITANIC/
├── README.md                  ← this file
├── LICENSE
├── requirements.txt
├── scripts/                   ← the pipeline
├── config/                    ← rule tables
├── schema/                    ← TEI schema
├── docs/                      ← technical reference
├── output/                    ← created by the pipeline (section 5)
└── DATA/                      ← create this folder yourself
    └── ICE-corpus/
        ├── ICE_CAN_Originals/     Canada       S1A-001.TXT … W2F-020.TXT
        ├── ICE_HK_Originals/      Hong Kong    S1A-001.txt … w2f-014.txt
        ├── ICE_IND_Originals/     India        S1a-001.txt … W2F-020.txt
        ├── ICE_IRE_Originals/     Ireland      "S1A-001 Riding.txt" …
        ├── ICE_JA_Originals/      Jamaica      S1A-001.TXT …
        ├── ICE_NZ_Originals/      New Zealand  S1A001.TXT … W2F020.TXT
        ├── ICE_PHI_Originals/     Philippines  S1A-001.txt …
        ├── ICE_SIN_Originals/     Singapore    S1A-001.TXT …
        ├── ICE_GB_Originals/
        │   ├── icegb_spoken.txt
        │   └── icegb_written.txt
        ├── ICE_EA_Originals/
        │   └── iceea_raw.txt
        └── ICE_NIG_Originals/
            ├── spoken/
            │   └── <genre folder>/      e.g. "broadcast discussions/bdis_18.txt"
            └── written/
                └── <genre folder>/      e.g. "academic_humanities/AHum_01.xml"
```

The rules per type of component:

| Component | How the files must be stored |
|---|---|
| Canada, Hong Kong, India, Ireland, Jamaica, New Zealand, Philippines, Singapore | All text files of the component **directly in its folder** (no subfolders), spoken and written together. Only `.txt` files are read (any case: `.TXT`, `.txt`). The pipeline tells spoken from written by the **first letter of the file name**: `S…` = spoken, `W…` = written. Anything after the ICE code in the name (Ireland: `S1A-001 Riding.txt`) is fine. |
| Great Britain | The two master files `icegb_spoken.txt` and `icegb_written.txt`, with exactly these names. |
| East Africa | The single master file `iceea_raw.txt` (spoken and written, Kenya and Tanzania together). |
| Nigeria | Two subfolders `spoken/` and `written/`, each with one subfolder per genre. Spoken texts are `.txt`, written texts are `.xml`. Folder and file names may be anything. |

Other files in these folders (documentation, `.DS_Store`, hidden files) are ignored.
Folders not listed here (e.g. ICE Australia, ICE Sri Lanka) are not processed.

## 4. Run the pipeline

From the repository folder (with the environment activated):

```bash
python3 scripts/run_pipeline.py
```

This processes all 22 corpus parts and takes several minutes.

To run only some parts, name them with `--targets`:

```bash
python3 scripts/run_pipeline.py --targets ice_canada_spoken ice_canada_written
```

The available names are `ice_<component>_spoken` and `ice_<component>_written`, with
`<component>` one of: `canada`, `ea`, `gb`, `hk`, `india`, `ireland`, `jamaica`, `nigeria`,
`nz`, `philippines`, `singapore`.

**If you don't have all components**, you must use `--targets` and name only the parts
whose data is in `DATA/ICE-corpus/`. Without `--targets` the pipeline tries to read every
component and stops with a `FileNotFoundError` at the first one that is missing, leaving
`output/result/` incomplete.

> **Warning:** each run first **deletes** `output/result/`, `output/stats/` and
> `output/validation/` and then writes them anew. Copy anything you want to keep out of
> these folders before running. A `--targets` run also clears them, so afterwards they contain
> only the parts you named.

## 5. What you get

```text
output/
├── result/                         the cleaned corpus
│   ├── ICE_Canada/
│   │   ├── Spoken/s1a001_1.xml      one file per text
│   │   └── Written/w1a001_1.xml
│   └── ICE_GB/ …  ICE_EA/ …  ICE_NIG/ …  (same layout for every component)
├── stats/                          counts and reports (CSV, JSON, plots)
└── validation/                     one validation report per corpus part (JSON)
```

**File names.** Each output file is one ICE text: `s1a001.xml` for the text `S1A-001`.
Where a source file holds several separate texts (subtexts, e.g. several letters in one
file), they are numbered: `w1b006_1.xml`, `w1b006_2.xml`, ….

**Inside a file.** Every file is a TEI document. The text is split into `<s>` elements,
one per text unit as marked in the source; written texts also have `<p>` (paragraphs),
and texts with headings have `<div>` and `<head>`:

```xml
<text xml:id="ice_canada_s1a001_t1">
  <body>
    <s xml:id="ice_canada_s1a001_t1_s1_a">Hi <pause type="short"/> how are you</s>
    <s xml:id="ice_canada_s1a001_t1_s2_b">Fine thanks</s>
  </body>
</text>
```

In spoken texts the sentence ID ends in the speaker (`_a` = speaker A). Pauses, laughter,
unclear words, pseudonymised names, editorial comments etc. are converted to standard
TEI elements (overlap markup is removed); [`docs/technical_reference.md`](docs/technical_reference.md) lists the mappings.

**Getting plain text.** For the words actually said or written, take the text of the
`<s>` elements and leave out the content of `<surplus>` (extra-corpus material), `<reg>`
(compilers' normalisations), `<desc>` (descriptions of left-out material) and
`<note type="editorial">` (compilers' comments).

**The most useful reports in `output/stats/`:**

| File | What it tells you |
|---|---|
| `output_manifest.csv` | One row per corpus part: number of source files, texts, paragraphs and sentences, validation status |
| `word_counts_comparison.csv` | Words per file before and after cleaning |
| `sentence_counts_comparison.csv` | Text units in the source vs. `<s>` in the output, per file |
| `source_emendation_log.csv` | Every typo the pipeline corrected in the sources, with the place and the correction |
| `final_xml_tag_inventory.csv` | Which XML elements occur in the output, and how often |
| `residual_source_markup_audit.csv` | Source markup that could not be converted (should be close to empty) |
| `release_checks.json` | Summary of all checks |
| `plots/` | Charts of the counts |

## 6. Check the output

`output/validation/validation_<corpus part>.json` (e.g. `validation_ice_canada_spoken.json`)
checks all files of one corpus part: whether the XML is well-formed and follows the
pipeline's rules (unique IDs, nesting, allowed elements, no leftover source markup). It
also gives the totals of texts, paragraphs and sentences. A part is fine when
`"validation_passed"` is `true` and the `"errors"` list is empty.

To check the files against the TEI schema, use `schema/tei_minimal.rng`
with any RelaxNG validator, e.g.:

```bash
xmllint --noout --relaxng schema/tei_minimal.rng output/result/ICE_Canada/Spoken/*.xml
```

## 7. If something in the output is wrong

- **A typo in a source file** (a broken tag such as `<130>` or `< w>`) is fixed in the
  pipeline, never in the source file. One-off fixes for a single file go into
  `FILE_CORRECTIONS` in `scripts/shared/source_corrections.py` (the file name, the exact
  wrong text and its replacement); typos that recur go into the rule lists in the same
  file. Every applied fix is listed in `output/stats/source_emendation_log.csv`.
- **A tag converted the wrong way:** the mappings are in `scripts/rules/family_dispatch.py`
  and `scripts/families/tei_retarget.py`, the label rules in `config/`.

After a change, run the pipeline again (section 4).
