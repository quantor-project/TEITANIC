from __future__ import annotations
import numpy as np


import json
import sys
from collections import defaultdict
from pathlib import Path

sys.dont_write_bytecode = True

if __package__ is None or __package__ == "":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from shared.stats import region_from_corpus_name
from shared.xml_io import parse_xml

"""Analyse XML tag overlap across ICE components in the cleaned output.

Standalone script -- not part of the run_pipeline.py pipeline, and not wired into it.
Scans every cleaned output XML file under output/result/, collects each ICE
component's (country's) set of distinct XML element tag names inside <body>
(so the TEI header and the <TEI>/<text>/<body> scaffolding every file has are
left out), separately for spoken and written texts, and renders one plot per
channel in output/stats/plots/:

- tag_overlap_upset_by_tag_<channel>.png: a presence matrix in UpSet style --
  rows = the tag names (shown as <tag>), columns = the 11 components in the fixed
  order of config/corpus_colors.json, a filled dot where the component uses the
  tag. The top bars give each component's number of tags, the left bars each
  tag's number of components. "Which components use this tag?"

(An UpSet plot over combinations of components, tag_overlap_upset_<channel>.png,
was dropped on 2026-12-08.)

Run with:
    python3 scripts/tag_overlap_analysis.py
(or whichever interpreter has lxml/matplotlib installed -- see requirements.txt)
"""




CHANNELS = ("spoken", "written")
COMPONENT_DISPLAY_NAMES = {
    "canada": "Canada",
    "ea": "East Africa",
    "gb": "Great Britain",
    "hk": "Hong Kong",
    "india": "India",
    "ireland": "Ireland",
    "jamaica": "Jamaica",
    "nigeria": "Nigeria",
    "nz": "New Zealand",
    "philippines": "Philippines",
    "singapore": "Singapore",
}


def display_name(component: str) -> str:
    return COMPONENT_DISPLAY_NAMES.get(component, component)


def component_tag_sets(result_root: Path, channel: str) -> dict[str, set[str]]:
    """{component: {"<tag_name>", ...}} -- the set of distinct XML element tag names
    appearing inside <body> in that component's cleaned output files of one channel
    (the files under a "Spoken" or "Written" directory). Each file's
    component is read from its own <title> ("<target_name> <canonical_file_id>",
    e.g. "ice_nz_spoken s2b028") rather than inferred from directory layout,
    which differs across corpora (ICE_EA/Spoken, ICE_NIG/Spoken,
    ICE_GB/Spoken, ...)."""
    tag_sets: dict[str, set[str]] = defaultdict(set)
    for xml_path in sorted(result_root.rglob("*.xml")):
        if xml_path.parent.name.lower() != channel:
            continue
        tree = parse_xml(xml_path)
        root = tree.getroot()
        title_el = root.find("./teiHeader/fileDesc/titleStmt/title")
        title = (title_el.text or "").strip() if title_el is not None else ""
        target_name = title.split(" ", 1)[0] if title else ""
        component = region_from_corpus_name(target_name) if target_name else "unknown"
        for body in root.iter("body"):
            for element in body.iterdescendants():
                tag_sets[component].add(f"<{element.tag}>")
    return dict(tag_sets)


def tag_component_sets(tag_sets: dict[str, set[str]]) -> dict[str, set[str]]:
    """Invert component_tag_sets()'s {component: {tag, ...}} into
    {tag: {component, ...}} -- the set of components that use each tag."""
    tag_to_components: dict[str, set[str]] = defaultdict(set)
    for component, tags in tag_sets.items():
        for tag in tags:
            tag_to_components[tag].add(component)
    return dict(tag_to_components)


def load_component_colors(color_scheme_path: Path) -> tuple[list[str], dict[str, str]]:
    """(fixed component order, {component: color}) from config/corpus_colors.json."""
    if not color_scheme_path.exists():
        return [], {}
    data = json.loads(color_scheme_path.read_text(encoding="utf-8"))
    return list(data.get("order", [])), dict(data.get("colors", {}))


# Font sizes for both plots (matplotlib defaults are 10pt, which is too small once the
# figures are scaled down on a slide or page).
PLOT_FONT_RC = {
    "font.size": 15,
    "axes.labelsize": 16,
    "xtick.labelsize": 15,
    "ytick.labelsize": 15,
}
TITLE_FONT_SIZE = 20
COUNT_LABEL_FONT_SIZE = 13


def plot_tag_presence_matrix(
    tag_sets: dict[str, set[str]],
    out_path: Path,
    component_order: list[str],
    component_colors: dict[str, str],
    title: str,
) -> None:
    """One row per tag and one column per component (not per group of components
    with identical tag sets, which is what an UpSet plot of {tag: {component, ...}}
    would give), with a filled dot where the component uses the tag."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    components = [c for c in component_order if c in tag_sets] + sorted(c for c in tag_sets if c not in component_order)
    tag_to_components = tag_component_sets(tag_sets)
    tags = sorted(tag_to_components, key=lambda tag: (-len(tag_to_components[tag]), tag))

    # Columns: left bars | tag labels (empty axes area) | dot matrix.
    fig = plt.figure(figsize=(0.45 * len(components) + 5.4, 0.32 * len(tags) + 2.6))
    grid = fig.add_gridspec(
        2, 3, width_ratios=(1.4, 1.6, 0.45 * len(components)), height_ratios=(1.6, 0.32 * len(tags)), wspace=0, hspace=0.02
    )
    matrix_ax = fig.add_subplot(grid[1, 2])
    top_ax = fig.add_subplot(grid[0, 2], sharex=matrix_ax)
    left_ax = fig.add_subplot(grid[1, 0], sharey=matrix_ax)

    x = np.arange(len(components))
    y = np.arange(len(tags))
    for row in y[::2]:
        matrix_ax.axhspan(row - 0.5, row + 0.5, color="#f3f6fb", zorder=0)
    for column, component in enumerate(components):
        used = [row for row, tag in enumerate(tags) if tag in tag_sets[component]]
        unused = [row for row, tag in enumerate(tags) if tag not in tag_sets[component]]
        matrix_ax.scatter([column] * len(unused), unused, s=90, color="#dbe5f4", zorder=2)
        matrix_ax.scatter([column] * len(used), used, s=90, color="#2a78d6", zorder=3)
    matrix_ax.set_xticks(x, components, rotation=45, ha="right")
    matrix_ax.set_xlim(-0.6, len(components) - 0.4)
    matrix_ax.set_ylim(len(tags) - 0.5, -0.5)
    matrix_ax.set_yticks(y, tags)
    matrix_ax.tick_params(axis="y", left=False, pad=6)
    matrix_ax.tick_params(axis="x", bottom=False)
    for spine in matrix_ax.spines.values():
        spine.set_visible(False)

    tag_counts = [len(tag_sets[component]) for component in components]
    bars = top_ax.bar(x, tag_counts, width=0.6, color=[component_colors.get(c, "#999999") for c in components])
    top_ax.bar_label(bars, padding=2, fontsize=COUNT_LABEL_FONT_SIZE)
    top_ax.set_ylabel("Tags")
    top_ax.tick_params(axis="x", bottom=False, labelbottom=False)
    top_ax.spines[["top", "right"]].set_visible(False)

    component_counts = [len(tag_to_components[tag]) for tag in tags]
    left_ax.barh(y, component_counts, height=0.6, color="#2a78d6")
    # The x axis is reversed (bars grow to the left), so the count goes just left of the
    # bar end, right-aligned there (bar_label would put it on top of the bar).
    for row, count in zip(y, component_counts):
        left_ax.annotate(
            str(count), (count, row), xytext=(-4, 0), textcoords="offset points",
            ha="right", va="center", fontsize=COUNT_LABEL_FONT_SIZE,
        )
    # Reversed x axis (bars grow to the left), with room for the count labels.
    left_ax.set_xlim(max(component_counts) * 1.35, 0)
    left_ax.set_xlabel("Components")
    left_ax.tick_params(axis="y", left=False, labelleft=False)
    left_ax.spines[["top", "left", "right"]].set_visible(False)

    fig.suptitle(title, fontsize=TITLE_FONT_SIZE)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=160, bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    project_root = Path(__file__).resolve().parents[1]
    result_root = project_root / "output" / "result"
    plots_dir = project_root / "output" / "stats" / "plots"
    color_scheme_path = project_root / "config" / "corpus_colors.json"
    component_order, component_colors = load_component_colors(color_scheme_path)
    # Plot labels use the spelled-out component names; colors and order follow them.
    component_order = [display_name(component) for component in component_order]
    component_colors = {display_name(component): color for component, color in component_colors.items()}
    import matplotlib

    matplotlib.rcParams.update(PLOT_FONT_RC)

    for channel in CHANNELS:
        by_tag_out_path = plots_dir / f"tag_overlap_upset_by_tag_{channel}.png"

        tag_sets = {display_name(component): tags for component, tags in component_tag_sets(result_root, channel).items()}
        all_tags = sorted({tag for tags in tag_sets.values() for tag in tags})
        print(f"{channel}: scanned {len(tag_sets)} components, {len(all_tags)} distinct XML tag names.")
        for component in sorted(tag_sets, key=lambda c: -len(tag_sets[c])):
            print(f"  {component:15s} {len(tag_sets[component])} tags")

        plot_tag_presence_matrix(
            tag_sets,
            by_tag_out_path,
            component_order,
            component_colors,
            f"TEI tags used in each ICE component ({channel})",
        )
        print(f"Wrote {by_tag_out_path}")


if __name__ == "__main__":
    main()
