#!/usr/bin/env python3
"""Convert PlantUML sequence-diagram source to a browser-friendly format.

Supported targets:

* sequencediagram.org syntax, written as ``<stem>-SD.puml`` (default);
* Mermaid sequence-diagram syntax, written as ``<stem>-MM.mmd``.

The converter is intentionally dependency-free and works line by line.  It
covers the sequence-diagram subset used in this repository and the common
PlantUML constructs that have a direct equivalent in either target.

Usage:
    python platform/scripts/puml_to_sequencediagram.py diagram.puml
    python platform/scripts/puml_to_sequencediagram.py diagram.puml -f mermaid
    python platform/scripts/puml_to_sequencediagram.py diagram.puml -f mermaid --extension .puml
    python platform/scripts/puml_to_sequencediagram.py a.puml b.puml
    python platform/scripts/puml_to_sequencediagram.py diagram.puml -o out.txt
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

# Participant types that sequencediagram.org draws as an icon.  The site uses
# ``icon <name>`` for all of them; only ``participant``/``rparticipant`` are
# native box participants.
ICON_PARTICIPANT_TYPES = {
    "actor",
    "ai",
    "balancer",
    "boundary",
    "browser",
    "cache",
    "client",
    "cloud",
    "control",
    "database",
    "datalake",
    "email",
    "entity",
    "file",
    "firewall",
    "gateway",
    "globe",
    "identity",
    "mobile",
    "monitor",
    "person",
    "queue",
    "schedule",
    "server",
    "storage",
    "stream",
    "vault",
    "warehouse",
    "worker",
}

# Participant keyword -> sequencediagram.org declaration prefix.  Every icon
# type listed by the site is accepted, so sources that already use names such
# as ``client`` or ``server`` are handled too.
PARTICIPANT_TYPE_MAP = {
    "participant": "participant",
    "rparticipant": "rparticipant",
    # PlantUML's collections icon has no direct equivalent; storage is the
    # closest built-in icon and keeps the "stack of records" meaning.
    "collections": "icon storage",
}
for _icon_type in ICON_PARTICIPANT_TYPES:
    PARTICIPANT_TYPE_MAP[_icon_type] = f"icon {_icon_type}"

# Participant types that Mermaid sequence diagrams understand.  Everything
# else is rendered as a plain participant.
MERMAID_PARTICIPANT_TYPES = {
    "actor",
    "boundary",
    "collections",
    "control",
    "database",
    "entity",
    "participant",
    "queue",
}

_PARTICIPANT_TYPE_NAMES = sorted(PARTICIPANT_TYPE_MAP, key=len, reverse=True)
PARTICIPANT_DECL_RE = re.compile(
    r"^(?P<type>" + "|".join(_PARTICIPANT_TYPE_NAMES) + r")\s+"
    # A line such as "client -> DB" is a message, not a declaration.
    r"(?P<rest>(?!(?:[<>]|[-.]|[ox][-.<>])).*)$"
)

# An arrow token.  It is deliberately permissive; the splitter rejects tokens
# that do not contain an arrow head or a dotted/dashed line.
ARROW_TOKEN_RE = re.compile(
    r"(?:<{1,2})?(?:o|x)?(?:-{1,2}|\.{1,2})(?:o|x)?(?:>{1,2})?"
)

# Lines that begin a fragment or a fragment-like block.  They are passed
# through unchanged (after light normalization).
FRAGMENT_RE = re.compile(
    r"^(?:alt|opt|loop|par|break|critical|group|seq|strict|neg|ignore|consider|assert|region)\b"
)

DROP_BLOCK_STARTS = {
    "legend": "endlegend",
    "header": "endheader",
    "footer": "endfooter",
    "center": "endcenter",
}

# Keywords that never introduce a message.  Used by the participant pre-scan
# so hyphenated words such as "Fan-out" are not mistaken for arrows.
NON_MESSAGE_KEYWORDS = {
    "activate",
    "alt",
    "assert",
    "autonumber",
    "box",
    "break",
    "caption",
    "center",
    "consider",
    "create",
    "critical",
    "deactivate",
    "destroy",
    "else",
    "end",
    "footer",
    "group",
    "header",
    "hide",
    "ignore",
    "legend",
    "loop",
    "mainframe",
    "neg",
    "newpage",
    "note",
    "hnote",
    "rnote",
    "opt",
    "par",
    "participantgroup",
    "ref",
    "region",
    "scale",
    "seq",
    "skinparam",
    "space",
    "strict",
    "title",
}


@dataclass
class ConversionContext:
    # Ordered participant references (alias when one was declared, otherwise
    # the raw name).  Used to expand PlantUML's ``note across``.
    participants: list[str] = field(default_factory=list)
    participant_set: set[str] = field(default_factory=set)
    warnings: list[tuple[int, str]] = field(default_factory=list)
    # Stack used to translate PlantUML's ``return`` statement.
    call_stack: list[tuple[str, str]] = field(default_factory=list)
    # Declared participant type by alias (actor, database, queue, ...).
    participant_types: dict[str, str] = field(default_factory=dict)
    # Participants with an explicit declaration in the source.
    declared_participants: set[str] = field(default_factory=set)
    # Participants already emitted in the generated Mermaid document.
    emitted_participants: set[str] = field(default_factory=set)
    # Open Mermaid blocks (loop/alt/par/box/...) for else/and/end mapping.
    block_stack: list[str] = field(default_factory=list)
    # Active activation depth per participant, used to avoid Mermaid's
    # "inactivate an inactive participant" error.
    active_counts: dict[str, int] = field(default_factory=dict)

    def add_participant(self, name: str | None) -> None:
        if not name:
            return
        name = name.strip()
        if not name or name in self.participant_set:
            return
        self.participant_set.add(name)
        self.participants.append(name)

    def warn(self, line_number: int, message: str) -> None:
        self.warnings.append((line_number, message))

    def note_across_refs(self) -> str | None:
        if not self.participants:
            return None
        first = self.participants[0]
        last = self.participants[-1]
        return first if first == last else f"{first},{last}"


def unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return value[1:-1]
    return value


def strip_stereotypes(value: str) -> str:
    return re.sub(r"<<.*?>>", "", value).strip()


def strip_order(value: str) -> str:
    return re.sub(r"\s+order\s+\d+\b", "", value).strip()


def is_word_boundary(value: str, index: int) -> bool:
    before = value[index - 1] if index > 0 else ""
    after = value[index + 2] if index + 2 < len(value) else ""
    return (not before or not (before.isalnum() or before == "_")) and (
        not after or not (after.isalnum() or after == "_")
    )


def find_as_outside_quotes(value: str) -> int | None:
    in_quotes = False
    escaped = False
    for index, char in enumerate(value):
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if char == '"':
            in_quotes = not in_quotes
            continue
        if (
            not in_quotes
            and value.startswith("as", index)
            and is_word_boundary(value, index)
        ):
            return index
    return None


def declaration_alias(rest: str) -> str | None:
    """Return the participant reference used in messages and note spans."""
    rest = strip_stereotypes(rest)
    rest = strip_order(rest)
    if not rest:
        return None

    as_index = find_as_outside_quotes(rest)
    candidate = rest[as_index + 2 :].strip() if as_index is not None else rest
    first = re.match(r'("[^"]*"|\S+)', candidate)
    if first:
        return unquote(first.group(1))
    return None


def declaration_display(rest: str) -> str:
    """Return the human-readable name from a participant declaration."""
    rest = strip_stereotypes(rest)
    rest = strip_order(rest)
    if not rest:
        return ""

    as_index = find_as_outside_quotes(rest)
    display = rest[:as_index].strip() if as_index is not None else rest
    display = re.sub(r"(?:\s+#\S+)+$", "", display).strip()
    return unquote(display)


def clean_message_ref(value: str) -> str:
    """Drop PlantUML activation/create marks from a participant reference."""
    value = value.strip()
    value = re.sub(r"\s*(?:\+\+|--|\*\*|!!)\s*$", "", value)
    if value.startswith("*") and len(value) > 1:
        value = value[1:].lstrip()
    return value


def split_first_colon(value: str) -> tuple[str, str | None]:
    """Split at the first colon that is not inside a double-quoted string."""
    in_quotes = False
    escaped = False
    for index, char in enumerate(value):
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if char == '"':
            in_quotes = not in_quotes
            continue
        if char == ":" and not in_quotes:
            return value[:index], value[index + 1 :]
    return value, None


def split_arrow(head: str) -> tuple[str, str, str] | None:
    """Split ``left arrow right`` into its three parts."""
    # Prefer an arrow surrounded by whitespace: this is the usual PlantUML
    # form and avoids mistaking a hyphen inside a participant name for an arrow.
    for match in ARROW_TOKEN_RE.finditer(head):
        arrow = match.group(0)
        if not _is_arrow(arrow):
            continue
        before = head[: match.start()]
        after = head[match.end() :]
        if (not before or before[-1].isspace()) and (not after or after[0].isspace()):
            left = before.strip()
            right = after.strip()
            if left and right:
                return left, arrow, right

    # Fall back to the compact form (A->B, A<--B).
    for match in ARROW_TOKEN_RE.finditer(head):
        arrow = match.group(0)
        if not _is_arrow(arrow):
            continue
        left = head[: match.start()].strip()
        right = head[match.end() :].strip()
        if left and right:
            return left, arrow, right
    return None


def _is_arrow(token: str) -> bool:
    if not token:
        return False
    # A direction is unambiguous.
    if "<" in token or ">" in token:
        return True
    # Failure/circle heads such as -x and x- have no angle brackets.  A bare
    # "-" is not an arrow; treating it as one would split "my-service->B".
    if "-" in token and re.fullmatch(r"[-xo]+", token):
        return "x" in token or "o" in token
    # Do not treat the ".o" in "operations.shift.offer" as an arrow.
    return False


def normalize_arrow(arrow: str) -> tuple[str, list[str]]:
    notes: list[str] = []

    if "." in arrow:
        arrow = arrow.replace(".", "-")
        notes.append("dotted arrow converted to dashed arrow")

    if "o" in arrow:
        arrow = arrow.replace("o", "")
        notes.append("circle arrow head 'o' has no sequencediagram.org equivalent and was dropped")

    # sequencediagram.org expresses a failure with a bare x head, not ->x/>x.
    if ">x" in arrow or "x>" in arrow:
        arrow = arrow.replace(">x", "x").replace("x>", "x")
        notes.append("failure arrow head normalized to 'x'")

    return arrow, notes


def normalize_participant_refs(refs: str) -> str:
    return re.sub(r"\s*,\s*", ",", refs.strip())


def convert_participant_declaration(line: str, ctx: ConversionContext, line_number: int) -> str:
    match = PARTICIPANT_DECL_RE.match(line)
    if not match:
        return line
    plantuml_type = match.group("type")
    rest = match.group("rest").strip()

    if not rest:
        ctx.warn(line_number, f"empty {plantuml_type} declaration")
        return line

    rest = strip_stereotypes(rest)
    if re.search(r"\border\s+\d+\b", rest):
        ctx.warn(line_number, "PlantUML 'order' keyword dropped; sequencediagram.org keeps declaration order")
        rest = strip_order(rest)

    target_type = PARTICIPANT_TYPE_MAP[plantuml_type]
    if plantuml_type == "collections":
        ctx.warn(line_number, "PlantUML 'collections' mapped to 'icon storage'")

    ctx.add_participant(declaration_alias(rest))
    return f"{target_type} {rest}"


def parse_box_parts(
    line: str, ctx: ConversionContext, line_number: int
) -> tuple[str | None, str | None]:
    """Split a PlantUML box declaration into its color and title."""
    rest = line[len("box") :].strip()
    if not rest:
        return None, None

    # Extract the quoted title first so a '#' inside the title is not mistaken
    # for the box color.
    title_match = re.search(r'"(?:[^"\\]|\\.)*"', rest)
    if title_match:
        title: str | None = unquote(title_match.group(0))
        rest = (rest[: title_match.start()] + rest[title_match.end() :]).strip()
    else:
        title = None

    color_match = re.search(r"#[^\s]+", rest)
    color = color_match.group(0) if color_match else None
    if color_match:
        rest = (rest[: color_match.start()] + rest[color_match.end() :]).strip()

    if title is None:
        title = rest
        rest = ""

    if rest:
        ctx.warn(line_number, f"unexpected text in box declaration ignored: {rest!r}")

    return color, title


def parse_box(line: str, ctx: ConversionContext, line_number: int) -> str:
    color, title = parse_box_parts(line, ctx, line_number)
    # sequencediagram.org does not strip quotes from participantgroup labels.
    parts = ["participantgroup"]
    if color:
        parts.append(color)
    if title:
        parts.append(title)
    return " ".join(parts)


def convert_note_single(line: str, ctx: ConversionContext, line_number: int) -> str:
    keyword = "note"
    if line.startswith("hnote") or line.startswith("rnote"):
        keyword = "note"
        ctx.warn(line_number, f"PlantUML {line.split()[0]} mapped to 'note'")

    head, text = split_first_colon(line)
    if text is None:
        # The caller should have treated this as a block; keep it readable.
        ctx.warn(line_number, "malformed note without ':' left unchanged")
        return line

    head = re.sub(r"^(hnote|rnote|note)\b", keyword, head, count=1).strip()
    head = re.sub(r"^note\s+across\b", "note over", head, count=1)
    across = re.fullmatch(r"note\s+over\s+(#[^\s]+)?", head)
    if across:
        refs = ctx.note_across_refs()
        if refs:
            color = across.group(1)
            head = f"note over {refs}" + (f" {color}" if color else "")
    # Normalize the note target list (note over A, B -> note over A,B).
    head = re.sub(
        r"^(note\s+(?:over|left of|right of)\s+)(.*?)(\s*(?:#[^\s]+)?)$",
        lambda m: m.group(1) + normalize_participant_refs(m.group(2)) + m.group(3),
        head,
    )
    return f"{head}:{text.lstrip()}"


def convert_note_block(
    lines: list[str],
    start: int,
    ctx: ConversionContext,
) -> tuple[str, int]:
    """Convert a multiline note; return the output line and the next index."""
    line_number = start + 1
    header = lines[start].strip()
    content: list[str] = []
    index = start + 1
    while index < len(lines):
        current = lines[index].strip()
        if current.lower() == "end note":
            break
        content.append(current)
        index += 1

    if index >= len(lines):
        ctx.warn(line_number, "unterminated note block; end note was not found")

    if header.startswith("hnote") or header.startswith("rnote"):
        ctx.warn(line_number, f"PlantUML {header.split()[0]} mapped to 'note'")
        header = re.sub(r"^(hnote|rnote)\b", "note", header, count=1)

    header = re.sub(r"^note\s+across\b", "note over", header, count=1)
    header = re.sub(r"^note\s+over\s+", "note over ", header, count=1)
    header = header.strip()

    across = re.fullmatch(r"note\s+over\s*(#[^\s]+)?", header)
    if across:
        refs = ctx.note_across_refs()
        if refs:
            color = across.group(1)
            header = f"note over {refs}" + (f" {color}" if color else "")
        else:
            ctx.warn(line_number, "note across has no participants to span")
            header = "note over" + (f" {across.group(1)}" if across.group(1) else "")

    # PlantUML: note over A, B #color  ->  sequencediagram.org: note over A,B #color
    header = re.sub(
        r"^(note\s+(?:over|left of|right of)\s+)(.*?)(\s*(?:#[^\s]+)?)$",
        lambda m: m.group(1) + normalize_participant_refs(m.group(2)) + m.group(3),
        header,
    )

    text = r"\n".join(content)
    output = f"{header}:{text}"
    return output, index + (1 if index < len(lines) else 0)


def convert_ref_block(
    lines: list[str],
    start: int,
    ctx: ConversionContext,
) -> tuple[str, int]:
    line_number = start + 1
    header = lines[start].strip()
    content: list[str] = []
    index = start + 1
    while index < len(lines):
        current = lines[index].strip()
        if current.lower() == "end ref":
            break
        content.append(current)
        index += 1

    if index >= len(lines):
        ctx.warn(line_number, "unterminated ref block; end ref was not found")

    header = re.sub(
        r"^(ref\s+over\s+)(.*?)(\s*(?:#[^\s]+)?)$",
        lambda m: m.group(1) + normalize_participant_refs(m.group(2)) + m.group(3),
        header,
    )
    text = r"\n".join(content)
    return f"{header}:{text}", index + (1 if index < len(lines) else 0)


def convert_message(line: str, ctx: ConversionContext, line_number: int) -> str:
    head, text = split_first_colon(line)
    parts = split_arrow(head)
    if parts is None:
        ctx.warn(line_number, "could not find a message arrow; line left unchanged")
        return line

    left, arrow, right = parts
    arrow, notes = normalize_arrow(arrow)
    for note in notes:
        ctx.warn(line_number, note)

    if text is None:
        text = ""

    # PlantUML activation shortcuts on the target participant.
    activation = None
    shortcut = re.search(r"\s*(\+\+|--|\*\*|!!)\s*$", right)
    if shortcut:
        marker = shortcut.group(1)
        right = right[: shortcut.start()].rstrip()
        activation = {
            "++": f"activate {right}",
            "--": f"deactivate {right}",
            "**": f"create {right}",
            "!!": f"destroy {right}",
        }[marker]

    # Remember synchronous calls so PlantUML's return can be translated.
    if _is_call_arrow(arrow) and left != right:
        ctx.call_stack.append((left, right))

    result = f"{left}{arrow}{right}:{text.lstrip()}"
    if activation:
        result += "\n" + activation
    return result


def _is_call_arrow(arrow: str) -> bool:
    # Only synchronous/solid requests open a call frame.  Dashed arrows are
    # normally replies and should not be treated as calls.
    return arrow in {"->", "->>"} or ("-" in arrow and ">" in arrow and "--" not in arrow)


def convert_return(line: str, ctx: ConversionContext, line_number: int) -> str | None:
    text = line[len("return") :].strip()
    if not ctx.call_stack:
        ctx.warn(line_number, "return without a preceding call; line skipped")
        return None
    caller, callee = ctx.call_stack.pop()
    return f"{caller}<--{callee}:{text}"


def convert_autonumber(line: str, ctx: ConversionContext, line_number: int) -> str:
    rest = line[len("autonumber") :].strip()
    if not rest:
        return "autonumber"
    if rest in {"off", "stop"}:
        return "autonumber off"
    if rest == "resume":
        ctx.warn(line_number, "autonumber resume mapped to autonumber; numbering may restart")
        return "autonumber"
    if re.fullmatch(r"\d+", rest):
        return f"autonumber {rest}"
    if re.fullmatch(r"\d+\s+\d+", rest):
        start = rest.split()[0]
        ctx.warn(line_number, "autonumber step is not supported; only the start value was kept")
        return f"autonumber {start}"
    ctx.warn(line_number, f"autonumber format not supported; reduced to 'autonumber' (was: {rest!r})")
    return "autonumber"


def convert_skinparam(line: str, ctx: ConversionContext, line_number: int) -> str | None:
    body = line[len("skinparam") :].strip()
    if not body:
        return None

    lowered = body.lower()
    if lowered.startswith("defaultfontname "):
        value = body[len("defaultFontName ") :].strip()
        ctx.warn(line_number, "skinparam defaultFontName mapped to fontfamily")
        return f"fontfamily {unquote(value)}"
    if lowered.startswith("participantpadding "):
        value = body[len("ParticipantPadding ") :].strip()
        ctx.warn(line_number, "skinparam ParticipantPadding mapped to participantspacing")
        return f"participantspacing {value}"

    ctx.warn(line_number, f"unsupported skinparam dropped: {body}")
    return None


def convert_line(
    line: str,
    ctx: ConversionContext,
    line_number: int,
) -> str | None:
    stripped = line.strip()
    if not stripped:
        return ""

    # Target comment syntax.  PlantUML's single-quote comments are not valid.
    if stripped.startswith("'"):
        return "#" + stripped[1:]

    if stripped.startswith(("@startuml", "@enduml", "@sequence")):
        return None
    if stripped.startswith(("@", "!")):
        ctx.warn(line_number, f"PlantUML directive dropped: {stripped}")
        return None

    # Blocks are handled by the main loop; these are the single-line forms.
    if stripped == "end box":
        return "end"

    if stripped.startswith("box") and (stripped == "box" or stripped[3].isspace()):
        return parse_box(stripped, ctx, line_number)

    # Already in sequencediagram.org icon syntax.
    if stripped.startswith("icon "):
        icon_parts = stripped.split(None, 2)
        if len(icon_parts) >= 2 and icon_parts[1].lower() in ICON_PARTICIPANT_TYPES:
            ctx.add_participant(declaration_alias(stripped[len("icon ") :]))
            return stripped

    match = PARTICIPANT_DECL_RE.match(stripped)
    if match:
        return convert_participant_declaration(stripped, ctx, line_number)

    if stripped == "autonumber" or stripped.startswith("autonumber "):
        return convert_autonumber(stripped, ctx, line_number)

    if stripped == "skinparam" or stripped.startswith("skinparam "):
        return convert_skinparam(stripped, ctx, line_number)

    if stripped.startswith(("hide ", "left to right direction", "top to bottom direction")):
        ctx.warn(line_number, f"PlantUML layout/visibility directive dropped: {stripped}")
        return None

    if stripped.startswith("scale "):
        ctx.warn(line_number, f"PlantUML scale directive dropped: {stripped}")
        return None

    if stripped == "mainframe" or stripped.startswith("mainframe "):
        title = stripped[len("mainframe") :].strip()
        ctx.warn(line_number, "mainframe mapped to frame")
        return f"frame {title}".rstrip()

    if stripped == "newpage" or stripped.startswith("newpage "):
        ctx.warn(line_number, "newpage has no sequencediagram.org equivalent and was dropped")
        return None

    if stripped.startswith("caption "):
        ctx.warn(line_number, f"caption has no sequencediagram.org equivalent and was dropped: {stripped}")
        return None

    if stripped == "title" or stripped.startswith("title "):
        return stripped  # single-line title; blocks are handled by the main loop

    if stripped.startswith("==") and stripped.endswith("=="):
        return stripped

    if stripped.startswith("ref "):
        return stripped

    if stripped in {"...", "|||"}:
        return "space"
    if stripped.startswith("...") or stripped.startswith("|||"):
        ctx.warn(line_number, f"delay/separator text dropped, replaced with 'space': {stripped}")
        return "space"

    if re.match(r"^(activate|deactivate|destroy|create)\b", stripped):
        target = stripped.split()[1] if len(stripped.split()) > 1 else ""
        ctx.add_participant(target)
        return stripped

    if (
        FRAGMENT_RE.match(stripped)
        or stripped == "end"
        or stripped == "else"
        or stripped.startswith("else ")
    ):
        return stripped

    if re.match(r"^(?:note|hnote|rnote)\b", stripped):
        return convert_note_single(stripped, ctx, line_number)

    if stripped == "return" or stripped.startswith("return "):
        return convert_return(stripped, ctx, line_number)

    # Anything with an arrow is a message.
    if split_arrow(split_first_colon(stripped)[0]):
        return convert_message(stripped, ctx, line_number)

    ctx.warn(line_number, f"unrecognized line left unchanged: {stripped}")
    return stripped


def collect_participants(lines: list[str], ctx: ConversionContext) -> None:
    """Pre-scan the source so note across can span every participant."""
    in_note = False
    in_title = False
    in_ref = False
    in_macro: str | None = None
    in_drop: str | None = None
    in_block_comment = False

    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            continue

        if in_block_comment:
            if "'/" in stripped:
                in_block_comment = False
            continue
        if stripped.startswith("/'"):
            if "'/" not in stripped[2:]:
                in_block_comment = True
            continue

        if in_macro:
            if stripped.lower() == in_macro:
                in_macro = None
            continue
        if in_drop:
            if stripped.lower() == in_drop:
                in_drop = None
            continue
        if in_title:
            if stripped.lower() == "end title":
                in_title = False
            continue
        if in_note:
            if stripped.lower() == "end note":
                in_note = False
            continue
        if in_ref:
            if stripped.lower() == "end ref":
                in_ref = False
            continue

        if stripped.startswith("ref ") and split_first_colon(stripped)[1] is None:
            in_ref = True
            continue
        if stripped.startswith(("!procedure ", "!function ")):
            in_macro = "!endprocedure" if stripped.startswith("!procedure") else "!endfunction"
            continue

        if re.match(r"^(?:hnote|rnote|note)\b", stripped):
            _, text = split_first_colon(stripped)
            if text is None:
                in_note = True
            continue
        if stripped == "title":
            in_title = True
            continue
        first_word = stripped.split()[0].lower()
        if first_word in DROP_BLOCK_STARTS:
            in_drop = DROP_BLOCK_STARTS[first_word]
            continue

        if stripped.startswith("icon "):
            icon_parts = stripped.split(None, 2)
            if len(icon_parts) >= 2 and icon_parts[1].lower() in ICON_PARTICIPANT_TYPES:
                alias = declaration_alias(stripped[len("icon ") :])
                ctx.add_participant(alias)
                if alias:
                    ctx.declared_participants.add(alias)
                    ctx.participant_types.setdefault(alias, icon_parts[1].lower())
                continue

        match = PARTICIPANT_DECL_RE.match(stripped)
        if match:
            alias = declaration_alias(match.group("rest"))
            ctx.add_participant(alias)
            if alias:
                ctx.declared_participants.add(alias)
                ctx.participant_types.setdefault(alias, match.group("type").lower())
            continue

        if re.match(r"^(activate|deactivate|destroy|create)\b", stripped):
            parts = stripped.split()
            if len(parts) > 1:
                ctx.add_participant(parts[1])
            continue

        if stripped.startswith(("==", "#", "//", "'", "!", "@")):
            continue
        if stripped.split()[0].lower() in NON_MESSAGE_KEYWORDS:
            continue

        head, _ = split_first_colon(stripped)
        parts = split_arrow(head)
        if parts:
            left, _, right = parts
            ctx.add_participant(clean_message_ref(left))
            ctx.add_participant(clean_message_ref(right))


def convert_source(source: str) -> tuple[str, ConversionContext]:
    lines = source.splitlines()
    ctx = ConversionContext()
    collect_participants(lines, ctx)

    output: list[str] = ["@sequence"]
    index = 0
    in_block_comment = False

    while index < len(lines):
        raw = lines[index]
        stripped = raw.strip()
        line_number = index + 1

        if in_block_comment:
            if "'/" in stripped:
                in_block_comment = False
            index += 1
            continue

        if stripped.startswith("/'"):
            if "'/" not in stripped[2:]:
                in_block_comment = True
            index += 1
            continue

        # Multiline reference.
        if stripped.startswith("ref ") and split_first_colon(stripped)[1] is None:
            converted, index = convert_ref_block(lines, index, ctx)
            output.append(converted)
            continue

        # Multiline note (no colon on the header line).
        if re.match(r"^(?:hnote|rnote|note)\b", stripped):
            head, text = split_first_colon(stripped)
            if text is None:
                converted, index = convert_note_block(lines, index, ctx)
                output.append(converted)
                continue

        # Multiline title.
        if stripped == "title":
            content: list[str] = []
            index += 1
            while index < len(lines) and lines[index].strip().lower() != "end title":
                content.append(lines[index].strip())
                index += 1
            output.append("title " + r"\n".join(content))
            index += 1
            continue

        # Preprocessor macro definitions do not emit diagram entries.
        if stripped.startswith(("!procedure ", "!function ")):
            macro_end = "!endprocedure" if stripped.startswith("!procedure") else "!endfunction"
            ctx.warn(line_number, f"PlantUML macro block dropped: {stripped.split()[0]}")
            index += 1
            while index < len(lines) and lines[index].strip().lower() != macro_end:
                index += 1
            index += 1
            continue

        # PlantUML groups skinparams in a brace block.
        if stripped.startswith("skinparam") and stripped.endswith("{"):
            ctx.warn(line_number, "skinparam block has no sequencediagram.org equivalent and was dropped")
            index += 1
            while index < len(lines) and lines[index].strip() != "}":
                index += 1
            index += 1
            continue

        # Blocks that have no sequencediagram.org equivalent.
        block_end = None
        first_word = stripped.split()[0].lower() if stripped else ""
        if first_word in DROP_BLOCK_STARTS:
            block_end = DROP_BLOCK_STARTS[first_word]
            ctx.warn(line_number, f"{first_word} block has no sequencediagram.org equivalent and was dropped")
            index += 1
            while index < len(lines) and lines[index].strip().lower() != block_end:
                index += 1
            index += 1
            continue

        converted = convert_line(raw, ctx, line_number)
        if converted is not None:
            output.append(converted)
        index += 1

    # Remove runs of blank lines created by dropped directives, but keep
    # intentional spacing inside the source.
    compacted: list[str] = []
    for line in output:
        if line == "" and compacted and compacted[-1] == "":
            continue
        compacted.append(line)

    return "\n".join(compacted).rstrip() + "\n", ctx


# ---------------------------------------------------------------------------
# Mermaid sequence-diagram output
# ---------------------------------------------------------------------------

MERMAID_BLOCK_TYPES = {
    "alt",
    "opt",
    "loop",
    "par",
    "break",
    "critical",
}


def mermaid_escape(text: str) -> str:
    """Escape characters that Mermaid treats as comment/statement delimiters."""
    output: list[str] = []
    for char in text:
        if char == "#":
            output.append("#35;")
        elif char == ";":
            output.append("#59;")
        else:
            output.append(char)
    return "".join(output)


# PlantUML/HTML emphasis tags.  Mermaid sequence labels are plain text, so the
# tags are removed and only their content is kept.
MERMAID_TAG_RE = re.compile(
    r"</?(?:b|strong|i|em|u|underline|s|strike|del|code|color|size|back|font)"
    r"(?::[^>]*)?>",
    re.I,
)


def mermaid_markup(text: str, *, entities: bool) -> str:
    """Flatten the PlantUML text markup used in this repository.

    Mermaid sequence diagrams render note, message and title labels as plain
    text: only ``<br/>`` and ``#nnn;`` entity codes are interpreted.  Emphasis
    therefore cannot be preserved with HTML tags -- ``<b>Kafka</b>`` would be
    printed as-is -- so the markup is dropped and the text is kept.
    """
    text = (text or "").replace("\\n", "<br/>").replace("\n", "<br/>")
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text, flags=re.S)
    text = re.sub(r"(?<!:)//(?!//)(.+?)(?<!:)//", r"\1", text, flags=re.S)
    text = re.sub(r"~~(.+?)~~", r"\1", text, flags=re.S)
    text = re.sub(r'""(.+?)""', r"\1", text, flags=re.S)
    text = MERMAID_TAG_RE.sub("", text)
    if entities:
        return mermaid_escape(text)
    return text.replace("#", "").replace(";", "")


def mermaid_plain(text: str) -> str:
    """Text for titles, labels and names, where entity codes are not parsed."""
    return mermaid_markup(text, entities=False)


def mermaid_color(value: str | None) -> str:
    """Convert a PlantUML color to a Mermaid sequence box color."""
    if not value:
        return "transparent"
    value = value.strip()
    if value.startswith("#"):
        value = value[1:]
    value = value.split(";", 1)[0].strip()
    if not value or value.lower() in {"none", "transparent"}:
        return "transparent"
    if re.fullmatch(r"[0-9A-Fa-f]{6}", value):
        return "rgb({},{},{})".format(
            int(value[0:2], 16),
            int(value[2:4], 16),
            int(value[4:6], 16),
        )
    if re.fullmatch(r"[0-9A-Fa-f]{3}", value):
        return "rgb({},{},{})".format(
            int(value[0] * 2, 16),
            int(value[1] * 2, 16),
            int(value[2] * 2, 16),
        )
    return value


def convert_box_mermaid(line: str, ctx: ConversionContext, line_number: int) -> str:
    color, title = parse_box_parts(line, ctx, line_number)
    color_text = mermaid_color(color)
    title_text = mermaid_plain(title) if title else ""
    ctx.block_stack.append("box")
    if title_text:
        return f"box {color_text} {title_text}"
    return f"box {color_text}"


def convert_participant_declaration_mermaid(
    line: str, ctx: ConversionContext, line_number: int
) -> str:
    match = PARTICIPANT_DECL_RE.match(line)
    if not match:
        return f"%% {line}"
    plantuml_type = match.group("type").lower()
    rest = strip_stereotypes(match.group("rest").strip())
    rest = strip_order(rest)
    alias = declaration_alias(rest)
    display = declaration_display(rest)

    if not alias:
        ctx.warn(line_number, f"empty {plantuml_type} declaration")
        return f"%% {line}"

    ctx.add_participant(alias)
    ctx.declared_participants.add(alias)
    ctx.participant_types.setdefault(alias, plantuml_type)
    ctx.emitted_participants.add(alias)

    display_text = mermaid_plain(display) if display and display != alias else ""
    suffix = f" as {display_text}" if display_text else ""

    if plantuml_type == "actor":
        return f"actor {alias}{suffix}"
    if plantuml_type in {"participant", "rparticipant"}:
        return f"participant {alias}{suffix}"
    if plantuml_type in MERMAID_PARTICIPANT_TYPES:
        return f'participant {alias}@{{ "type": "{plantuml_type}" }}{suffix}'

    ctx.warn(
        line_number,
        f"participant type {plantuml_type!r} has no Mermaid sequence equivalent; using participant",
    )
    return f"participant {alias}{suffix}"


def mermaid_arrow(
    left: str, arrow: str, right: str, ctx: ConversionContext, line_number: int
) -> tuple[str, str, str]:
    raw = arrow
    if "." in raw:
        raw = raw.replace(".", "-")
        ctx.warn(line_number, "dotted arrow converted to dashed arrow")
    if "o" in raw:
        raw = raw.replace("o", "")
        ctx.warn(line_number, "circle arrow head 'o' has no Mermaid equivalent and was dropped")
    if ">x" in raw or "x>" in raw:
        raw = raw.replace(">x", "x").replace("x>", "x")
        ctx.warn(line_number, "failure arrow head normalized to 'x'")

    dotted = "--" in raw

    if "<" in raw and ">" in raw:
        return left, ("<<-->>" if dotted else "<<->>"), right

    if raw.startswith("x") and ">" in raw:
        ctx.warn(line_number, "arrow with both cross and arrow head reduced to a normal arrow")
        return right, ("-->>" if dotted else "->>"), left

    if raw.startswith("<"):
        return right, ("-->>" if dotted else "->>"), left

    if raw.startswith("x"):
        return right, ("--x" if dotted else "-x"), left

    if "x" in raw:
        return left, ("--x" if dotted else "-x"), right

    if ">" not in raw:
        return left, ("-->" if dotted else "->"), right

    return left, ("-->>" if dotted else "->>"), right


def mermaid_activation_line(
    name: str, ctx: ConversionContext, line_number: int, *, activate: bool
) -> str | None:
    if activate:
        ctx.active_counts[name] = ctx.active_counts.get(name, 0) + 1
        return f"activate {name}"
    depth = ctx.active_counts.get(name, 0)
    if depth <= 0:
        ctx.warn(
            line_number,
            f"deactivate {name} skipped: the participant is not active in Mermaid",
        )
        return None
    if depth == 1:
        ctx.active_counts.pop(name, None)
    else:
        ctx.active_counts[name] = depth - 1
    return f"deactivate {name}"


def mermaid_create_lines(name: str, ctx: ConversionContext) -> list[str]:
    if not name or name in ctx.emitted_participants:
        return []
    ctx.emitted_participants.add(name)
    plantuml_type = ctx.participant_types.get(name, "participant")
    if plantuml_type == "actor":
        return [f"create actor {name}"]
    if plantuml_type in MERMAID_PARTICIPANT_TYPES and plantuml_type not in {
        "actor",
        "participant",
    }:
        return [f'create participant {name}@{{ "type": "{plantuml_type}" }}']
    return [f"create participant {name}"]


def mermaid_destroy_lines(name: str, ctx: ConversionContext) -> list[str]:
    if not name:
        return []
    lines: list[str] = []
    if name not in ctx.emitted_participants:
        lines.append(f"participant {name}")
        ctx.emitted_participants.add(name)
    lines.append(f"destroy {name}")
    return lines


def convert_message_mermaid(line: str, ctx: ConversionContext, line_number: int) -> str:
    head, text = split_first_colon(line)
    parts = split_arrow(head)
    if parts is None:
        ctx.warn(line_number, "could not find a message arrow")
        return f"%% {line}"

    left, arrow, right = parts
    before: list[str] = []
    after: list[str] = []

    shortcut = re.search(r"\s*(\+\+|--|\*\*|!!)\s*$", right)
    if shortcut:
        marker = shortcut.group(1)
        right = right[: shortcut.start()].rstrip()
        if marker == "++":
            activation = mermaid_activation_line(right, ctx, line_number, activate=True)
            if activation:
                after.append(activation)
        elif marker == "--":
            activation = mermaid_activation_line(right, ctx, line_number, activate=False)
            if activation:
                after.append(activation)
        elif marker == "**":
            before.extend(mermaid_create_lines(right, ctx))
        elif marker == "!!":
            before.extend(mermaid_destroy_lines(right, ctx))

    if right.startswith("*") and len(right) > 1:
        right = right[1:].lstrip()
        before.extend(mermaid_create_lines(right, ctx))

    left, arrow, right = mermaid_arrow(left, arrow, right, ctx, line_number)
    if arrow in {"->", "->>"} and left != right:
        ctx.call_stack.append((left, right))

    body = mermaid_markup(text or "", entities=True)
    message = f"{left}{arrow}{right}:{body}"
    return "\n".join(before + [message] + after)


def convert_note_single_mermaid(
    line: str, ctx: ConversionContext, line_number: int
) -> str:
    head, text = split_first_colon(line)
    if text is None:
        ctx.warn(line_number, "malformed note without ':'")
        return f"%% {line}"

    if head.startswith(("hnote", "rnote")):
        ctx.warn(line_number, f"PlantUML {head.split()[0]} mapped to 'Note'")
    head = re.sub(r"^(hnote|rnote|note)\b", "Note", head, count=1).strip()
    head = re.sub(r"^Note\s+across\b", "Note over", head, count=1)
    head = re.sub(r"\s+#\S+", "", head).strip()

    if re.fullmatch(r"Note\s+over", head):
        refs = ctx.note_across_refs()
        if refs:
            head = f"Note over {refs}"
        else:
            ctx.warn(line_number, "note across has no participants to span")
            return f"%% {line}"

    head = re.sub(
        r"^(Note\s+(?:over|left of|right of)\s+)(.*)$",
        lambda m: m.group(1) + normalize_participant_refs(m.group(2)),
        head,
    )
    return f"{head}:{mermaid_markup(text, entities=True)}"


def convert_note_block_mermaid(
    lines: list[str], start: int, ctx: ConversionContext
) -> tuple[str, int]:
    line_number = start + 1
    header = lines[start].strip()
    content: list[str] = []
    index = start + 1
    while index < len(lines):
        current = lines[index].strip()
        if current.lower() == "end note":
            break
        content.append(current)
        index += 1

    if index >= len(lines):
        ctx.warn(line_number, "unterminated note block; end note was not found")

    if header.startswith(("hnote", "rnote")):
        ctx.warn(line_number, f"PlantUML {header.split()[0]} mapped to 'Note'")
    header = re.sub(r"^(hnote|rnote|note)\b", "Note", header, count=1).strip()
    header = re.sub(r"^Note\s+across\b", "Note over", header, count=1)
    header = re.sub(r"\s+#\S+", "", header).strip()

    across = re.fullmatch(r"Note\s+over\s*(#[^\s]+)?", header)
    if across:
        refs = ctx.note_across_refs()
        if refs:
            header = f"Note over {refs}"
        else:
            ctx.warn(line_number, "note across has no participants to span")
            return f"%% note line {line_number}", index + (1 if index < len(lines) else 0)

    header = re.sub(
        r"^(Note\s+(?:over|left of|right of)\s+)(.*)$",
        lambda m: m.group(1) + normalize_participant_refs(m.group(2)),
        header,
    )
    text = mermaid_markup("<br/>".join(content), entities=True)
    return f"{header}:{text}", index + (1 if index < len(lines) else 0)


def convert_ref_mermaid(line: str, ctx: ConversionContext, line_number: int) -> str:
    head, text = split_first_colon(line)
    match = re.match(r"^ref\s+over\s+(.*)$", head.strip())
    if not match or text is None:
        ctx.warn(line_number, "malformed ref statement")
        return f"%% {line}"
    refs = normalize_participant_refs(match.group(1))
    ctx.warn(line_number, "PlantUML ref has no Mermaid equivalent; rendered as Note over")
    return f"Note over {refs}:{mermaid_markup(text, entities=True)}"


def convert_ref_block_mermaid(
    lines: list[str], start: int, ctx: ConversionContext
) -> tuple[str, int]:
    line_number = start + 1
    header = lines[start].strip()
    content: list[str] = []
    index = start + 1
    while index < len(lines):
        current = lines[index].strip()
        if current.lower() == "end ref":
            break
        content.append(current)
        index += 1

    if index >= len(lines):
        ctx.warn(line_number, "unterminated ref block; end ref was not found")

    match = re.match(r"^ref\s+over\s+(.*)$", header)
    if not match:
        ctx.warn(line_number, "malformed ref block")
        return f"%% ref line {line_number}", index + (1 if index < len(lines) else 0)

    refs = normalize_participant_refs(match.group(1))
    ctx.warn(line_number, "PlantUML ref has no Mermaid equivalent; rendered as Note over")
    text = mermaid_markup("<br/>".join(content), entities=True)
    return f"Note over {refs}:{text}", index + (1 if index < len(lines) else 0)


def convert_return_mermaid(line: str, ctx: ConversionContext, line_number: int) -> str | None:
    text = line[len("return") :].strip()
    if not ctx.call_stack:
        ctx.warn(line_number, "return without a preceding call; line skipped")
        return None
    caller, callee = ctx.call_stack.pop()
    return f"{callee}-->>{caller}:{mermaid_markup(text, entities=True)}"


def convert_divider_mermaid(
    stripped: str, ctx: ConversionContext, line_number: int
) -> str:
    section = stripped.strip("=").strip() or "Section"
    refs = ctx.note_across_refs()
    if not refs:
        ctx.warn(line_number, "divider has no participants to span; kept as a comment")
        return f"%% == {section} =="
    ctx.warn(line_number, "divider rendered as Note over ...")
    return f"Note over {refs}:{mermaid_markup(section, entities=True)}"


def convert_fragment_mermaid(
    stripped: str, ctx: ConversionContext, line_number: int
) -> str:
    match = re.match(
        r"^(alt|opt|loop|par|break|critical|group|seq|strict|neg|ignore|consider|assert|region)"
        r"\b(.*)$",
        stripped,
    )
    if match:
        kind = match.group(1)
        # PlantUML fragment colors are written as alt#Gold, not part of the label.
        raw_rest = re.sub(r"^\s*#[^\s]+\s*", "", match.group(2).strip()).strip()
        rest = mermaid_plain(raw_rest)
        if kind in MERMAID_BLOCK_TYPES:
            ctx.block_stack.append(kind)
            return f"{kind} {rest}".rstrip()
        ctx.warn(line_number, f"fragment {kind!r} has no Mermaid equivalent; rendered as critical")
        ctx.block_stack.append("critical")
        return f"critical {rest}".rstrip()

    if stripped == "end":
        if ctx.block_stack:
            ctx.block_stack.pop()
        return "end"

    match = re.match(r"^(else|and|option)\b(.*)$", stripped)
    if match:
        kind = match.group(1)
        raw_rest = re.sub(r"^\s*#[^\s]+\s*", "", match.group(2).strip()).strip()
        rest = mermaid_plain(raw_rest)
        top = ctx.block_stack[-1] if ctx.block_stack else ""
        if kind == "else":
            if top == "par":
                kind = "and"
            elif top == "critical":
                kind = "option"
        return f"{kind} {rest}".rstrip()

    return f"%% {stripped}"


def convert_autonumber_mermaid(
    line: str, ctx: ConversionContext, line_number: int
) -> str:
    rest = line[len("autonumber") :].strip()
    if not rest:
        return "autonumber"
    if rest in {"off", "stop"}:
        return "autonumber off"
    if rest == "resume":
        ctx.warn(line_number, "autonumber resume mapped to autonumber; numbering may restart")
        return "autonumber"
    if re.fullmatch(r"\d+(?:\.\d{1,2})?(?:\s+\d+(?:\.\d{1,2})?)?", rest):
        return f"autonumber {rest}"
    ctx.warn(line_number, f"autonumber format not supported; reduced to 'autonumber' (was: {rest!r})")
    return "autonumber"


def convert_line_mermaid(
    line: str, ctx: ConversionContext, line_number: int
) -> str | None:
    stripped = line.strip()
    if not stripped:
        return ""

    if stripped.startswith("'"):
        return "%%" + stripped[1:]

    if stripped.startswith(("@startuml", "@enduml", "@sequence")):
        return None
    if stripped.startswith(("@", "!")):
        ctx.warn(line_number, f"PlantUML directive dropped: {stripped}")
        return None

    if stripped == "end box":
        if ctx.block_stack:
            ctx.block_stack.pop()
        return "end"

    if stripped.startswith("box") and (stripped == "box" or stripped[3].isspace()):
        return convert_box_mermaid(stripped, ctx, line_number)

    if stripped.startswith("icon "):
        icon_parts = stripped.split(None, 2)
        if len(icon_parts) >= 3 and icon_parts[1].lower() in ICON_PARTICIPANT_TYPES:
            return convert_participant_declaration_mermaid(
                f"{icon_parts[1]} {icon_parts[2]}", ctx, line_number
            )

    match = PARTICIPANT_DECL_RE.match(stripped)
    if match:
        return convert_participant_declaration_mermaid(stripped, ctx, line_number)

    if stripped == "autonumber" or stripped.startswith("autonumber "):
        return convert_autonumber_mermaid(stripped, ctx, line_number)

    if stripped == "skinparam" or stripped.startswith("skinparam "):
        ctx.warn(line_number, f"unsupported skinparam dropped: {stripped}")
        return None

    if stripped.startswith(("hide ", "left to right direction", "top to bottom direction")):
        ctx.warn(line_number, f"PlantUML layout/visibility directive dropped: {stripped}")
        return None

    if stripped.startswith("scale "):
        ctx.warn(line_number, f"PlantUML scale directive dropped: {stripped}")
        return None

    if stripped == "mainframe" or stripped.startswith("mainframe "):
        ctx.warn(line_number, "mainframe has no Mermaid equivalent; kept as a comment")
        return f"%% mainframe: {stripped[len('mainframe') :].strip()}".rstrip()

    if stripped == "newpage" or stripped.startswith("newpage "):
        ctx.warn(line_number, "newpage has no Mermaid equivalent; kept as a comment")
        return "%% newpage"

    if stripped.startswith("caption "):
        ctx.warn(line_number, "caption has no Mermaid equivalent; kept as a comment")
        return f"%% caption: {stripped[len('caption') :].strip()}"

    if stripped == "title" or stripped.startswith(("title ", "title:")):
        text = stripped[len("title") :].strip()
        if text.startswith(":"):
            text = text[1:].strip()
        if not text:
            ctx.warn(line_number, "empty title skipped")
            return None
        return f"title: {mermaid_plain(text)}"

    if stripped.startswith("==") and "==" in stripped[2:]:
        return convert_divider_mermaid(stripped, ctx, line_number)

    if stripped.startswith("ref "):
        return convert_ref_mermaid(stripped, ctx, line_number)

    if stripped in {"...", "|||"}:
        ctx.warn(line_number, "delay/separator has no Mermaid equivalent; kept as a comment")
        return "%% delay"
    if stripped.startswith("...") or stripped.startswith("|||"):
        ctx.warn(line_number, "delay/separator has no Mermaid equivalent; kept as a comment")
        return f"%% delay: {stripped}"

    match = re.match(r"^(activate|deactivate|destroy|create)\b(.*)$", stripped)
    if match:
        kind = match.group(1)
        name = re.sub(r"\s+#\S+.*$", "", match.group(2).strip()).strip()
        # Accept both PlantUML "create A" and Mermaid-style "create participant A".
        name = re.sub(r"^(?:participant|actor)\s+", "", name).strip()
        if not name:
            ctx.warn(line_number, f"empty {kind} statement")
            return None
        if kind == "create":
            return "\n".join(mermaid_create_lines(name, ctx))
        if kind == "destroy":
            return "\n".join(mermaid_destroy_lines(name, ctx))
        if kind == "activate":
            if "#" in match.group(2):
                ctx.warn(line_number, "activation color has no Mermaid equivalent and was dropped")
            return mermaid_activation_line(name, ctx, line_number, activate=True)
        return mermaid_activation_line(name, ctx, line_number, activate=False)

    if (
        re.match(
            r"^(alt|opt|loop|par|break|critical|group|seq|strict|neg|ignore|consider|assert|region)\b",
            stripped,
        )
        or stripped == "end"
        or stripped == "else"
        or stripped.startswith("else ")
        or stripped == "and"
        or stripped.startswith("and ")
        or stripped == "option"
        or stripped.startswith("option ")
    ):
        return convert_fragment_mermaid(stripped, ctx, line_number)

    if re.match(r"^(?:note|hnote|rnote)\b", stripped):
        return convert_note_single_mermaid(stripped, ctx, line_number)

    if stripped == "return" or stripped.startswith("return "):
        return convert_return_mermaid(stripped, ctx, line_number)

    if split_arrow(split_first_colon(stripped)[0]):
        return convert_message_mermaid(stripped, ctx, line_number)

    ctx.warn(line_number, f"unrecognized line converted to a comment: {stripped}")
    return f"%% {stripped}"


def convert_source_mermaid(source: str) -> tuple[str, ConversionContext]:
    lines = source.splitlines()
    ctx = ConversionContext()
    collect_participants(lines, ctx)

    output: list[str] = ["sequenceDiagram"]
    index = 0
    in_block_comment = False

    while index < len(lines):
        raw = lines[index]
        stripped = raw.strip()
        line_number = index + 1

        if in_block_comment:
            if "'/" in stripped:
                in_block_comment = False
            index += 1
            continue

        if stripped.startswith("/'"):
            if "'/" not in stripped[2:]:
                in_block_comment = True
            index += 1
            continue

        if stripped.startswith("ref ") and split_first_colon(stripped)[1] is None:
            converted, index = convert_ref_block_mermaid(lines, index, ctx)
            output.append(converted)
            continue

        if re.match(r"^(?:hnote|rnote|note)\b", stripped):
            _, text = split_first_colon(stripped)
            if text is None:
                converted, index = convert_note_block_mermaid(lines, index, ctx)
                output.append(converted)
                continue

        if stripped == "title":
            content: list[str] = []
            index += 1
            while index < len(lines) and lines[index].strip().lower() != "end title":
                content.append(lines[index].strip())
                index += 1
            title_text = mermaid_plain("<br/>".join(content))
            if title_text:
                output.append(f"title: {title_text}")
            else:
                ctx.warn(line_number, "empty title block skipped")
            index += 1
            continue

        if stripped.startswith(("!procedure ", "!function ")):
            macro_end = "!endprocedure" if stripped.startswith("!procedure") else "!endfunction"
            ctx.warn(line_number, f"PlantUML macro block dropped: {stripped.split()[0]}")
            index += 1
            while index < len(lines) and lines[index].strip().lower() != macro_end:
                index += 1
            index += 1
            continue

        if stripped.startswith("skinparam") and stripped.endswith("{"):
            ctx.warn(line_number, "skinparam block has no Mermaid equivalent and was dropped")
            index += 1
            while index < len(lines) and lines[index].strip() != "}":
                index += 1
            index += 1
            continue

        first_word = stripped.split()[0].lower() if stripped else ""
        if first_word in DROP_BLOCK_STARTS:
            block_end = DROP_BLOCK_STARTS[first_word]
            ctx.warn(line_number, f"{first_word} block has no Mermaid equivalent and was dropped")
            index += 1
            while index < len(lines) and lines[index].strip().lower() != block_end:
                index += 1
            index += 1
            continue

        converted = convert_line_mermaid(raw, ctx, line_number)
        if converted is not None:
            output.append(converted)
        index += 1

    compacted: list[str] = []
    for line in output:
        if line == "" and compacted and compacted[-1] == "":
            continue
        compacted.append(line)

    return "\n".join(compacted).rstrip() + "\n", ctx


FORMAT_DEFAULTS = {
    "sequencediagram": ("-SD", ".puml", convert_source),
    "mermaid": ("-MM", ".mmd", convert_source_mermaid),
}


def output_path_for(input_path: Path, suffix: str, extension: str) -> Path:
    if input_path.suffix.lower() != ".puml":
        raise ValueError(f"input must have .puml extension: {input_path}")
    if input_path.stem.endswith(suffix):
        raise ValueError(f"input already looks converted ({suffix}): {input_path}")
    if not extension.startswith("."):
        extension = "." + extension
    return input_path.with_name(f"{input_path.stem}{suffix}{extension}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Convert PlantUML sequence diagrams to sequencediagram.org or Mermaid syntax."
        )
    )
    parser.add_argument("inputs", nargs="+", type=Path, help="PlantUML .puml file(s)")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        help="output file (only valid with a single input)",
    )
    parser.add_argument(
        "-f",
        "--format",
        choices=("sequencediagram", "sd", "mermaid", "mm"),
        default="sequencediagram",
        help="output format: sequencediagram (default) or mermaid",
    )
    parser.add_argument(
        "--suffix",
        default=None,
        help="suffix added to the input stem (default: -SD or -MM)",
    )
    parser.add_argument(
        "--extension",
        default=None,
        help="output extension (default: .puml for SD, .mmd for Mermaid)",
    )
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="do not print conversion warnings",
    )
    args = parser.parse_args(argv)

    if args.output and len(args.inputs) != 1:
        parser.error("-o/--output can only be used with one input file")

    format_name = "mermaid" if args.format in {"mermaid", "mm"} else "sequencediagram"
    default_suffix, default_extension, converter = FORMAT_DEFAULTS[format_name]
    suffix = args.suffix if args.suffix is not None else default_suffix
    extension = args.extension if args.extension is not None else default_extension

    exit_code = 0
    for input_path in args.inputs:
        try:
            source = input_path.read_text(encoding="utf-8-sig")
        except OSError as error:
            print(f"{input_path}: cannot read: {error}", file=sys.stderr)
            exit_code = 1
            continue

        try:
            converted, ctx = converter(source)
        except Exception as error:  # pragma: no cover - defensive CLI guard
            print(f"{input_path}: conversion failed: {error}", file=sys.stderr)
            exit_code = 1
            continue

        try:
            target_path = args.output or output_path_for(input_path, suffix, extension)
        except ValueError as error:
            print(f"{input_path}: {error}", file=sys.stderr)
            exit_code = 1
            continue

        if target_path.resolve() == input_path.resolve():
            print(f"{input_path}: refusing to overwrite the input file", file=sys.stderr)
            exit_code = 1
            continue

        try:
            target_path.write_text(converted, encoding="utf-8", newline="\n")
        except OSError as error:
            print(f"{target_path}: cannot write: {error}", file=sys.stderr)
            exit_code = 1
            continue

        print(f"{input_path} -> {target_path}")
        if ctx.warnings and not args.quiet:
            print(f"  {len(ctx.warnings)} warning(s):", file=sys.stderr)
            for line_number, message in ctx.warnings:
                print(f"    line {line_number}: {message}", file=sys.stderr)

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
