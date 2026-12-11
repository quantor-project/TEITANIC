from __future__ import annotations

from pathlib import Path


ENCODING_FALLBACKS = ("utf-8", "utf-8-sig", "cp1252", "latin-1")

# UTF-8 characters whose final byte was replaced by "?" in the source. The lost bytes
# (0x81/0x8D/0x9D) are exactly ones cp1252 leaves undefined, so the files presumably
# passed through a cp1252 conversion at some point. Only ICE_NIG written is affected
# (87 files, verified against every DATA component); without this repair one broken
# character fails strict UTF-8 for the whole file, which then falls back to cp1252 and
# turns every other non-ASCII character into mojibake ("â€œ" for a left quote).
# Each pattern is invalid UTF-8 on its own, so the repair never touches valid text.
# The restored byte was chosen from context:
#   e2 80 ? -> e2 80 9d  right double quote (closing, and occasionally used as opening)
#   cf ?    -> cf 81     Greek rho (ATec_05/ATec_06: "density ( rho )", "f ( mu , rho , ...")
#   e1 bb ? -> e1 bb 8d  "o" with dot below (AHum_07: Yoruba "omo")
LOST_FINAL_BYTE_REPAIRS = (
    (b"\xe2\x80?", b"\xe2\x80\x9d"),
    (b"\xcf?", b"\xcf\x81"),
    (b"\xe1\xbb?", b"\xe1\xbb\x8d"),
)


def read_text_with_fallback(path: Path) -> tuple[str, str]:
    """Read a source file and return (text, encoding used). Line endings are normalised to
    "\n": the ICE files mix "\r\n", "\r" and "\n" (even within one component), and copies
    of the corpus differ (e.g. after transfer via Windows), so everything after this point
    only ever sees "\n"."""
    text, encoding = _decode_with_fallback(path.read_bytes())
    return normalize_line_endings(text), encoding


def normalize_line_endings(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _decode_with_fallback(raw: bytes) -> tuple[str, str]:
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    repaired = repair_lost_final_bytes(raw)
    if repaired != raw:
        try:
            return repaired.decode("utf-8"), "utf-8+repaired-lost-bytes"
        except UnicodeDecodeError:
            pass
    for encoding in ENCODING_FALLBACKS[1:]:
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise UnicodeDecodeError("unknown", raw, 0, len(raw), "no supported decoding succeeded")


def repair_lost_final_bytes(raw: bytes) -> bytes:
    for broken, restored in LOST_FINAL_BYTE_REPAIRS:
        raw = raw.replace(broken, restored)
    return raw
