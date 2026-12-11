from __future__ import annotations

import re

from shared.models import Action


METADATA_RE = re.compile(r"^<@(?P<code>[A-Za-z0-9]+)>$")


def dispatch(label: str) -> Action | None:
    match = METADATA_RE.match(label)
    if not match:
        return None
    # These are single-point dateline codes (place/date/source/byline) in ICE-India
    # press reportage, e.g. "<@PR> BOMBAY {#}, <@DR> Jan. 5 {#} (<@SR> UNI, PTI {#}):".
    # There's no matching close marker, so no TEI-legal span to wrap them in -- drop
    # the code, keep the transcribed text that follows.
    return Action(kind="skip")

