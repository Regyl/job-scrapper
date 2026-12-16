"""Parse job descriptions and match exclusion phrases."""

import re
import unicodedata
from collections.abc import Iterable, Mapping
from html import unescape
from html.parser import HTMLParser
from pathlib import Path


HTML_BREAKS = set(
    "address article blockquote br dd div dl dt h1 h2 h3 h4 h5 h6 hr li ol p "
    "pre section table tbody td th thead tr ul".split()
)
HTML_TAG = re.compile(r"</?[a-z][^>]*>", re.I)


class DescriptionText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in HTML_BREAKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in HTML_BREAKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def html_text(value: str) -> str:
    if not HTML_TAG.search(value):
        decoded = unescape(value)
        if HTML_TAG.search(decoded):
            value = decoded
    parser = DescriptionText()
    parser.feed(value)
    parser.close()
    lines = "".join(parser.parts).splitlines()
    return "\n".join(line for raw in lines if (line := raw.strip()))


def normalize_text(value: str) -> str:
    value = "".join(char for char in value if unicodedata.category(char) != "Cf")
    value = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"\s*:\s*", ":", " ".join(value.split()))


def exclusion_patterns(phrases: Iterable[str]) -> list[re.Pattern[str]]:
    patterns = []
    for phrase in phrases:
        normalized = normalize_text(phrase)
        if normalized:
            patterns.append(re.compile(rf"(?<!\w){re.escape(normalized)}(?!\w)"))
    return patterns


def posting_description(payload: object, host: str | None, job_id: str) -> str:
    if not isinstance(payload, dict) or str(payload.get("id")).lower() != job_id.lower():
        raise ValueError("payload does not identify the requested posting")

    if host == "jobs.lever.co":
        fields = []
        for field in ("description", "additional"):
            markup = payload.get(field)
            plain = payload.get(field + "Plain")
            if isinstance(markup, str) and markup.strip():
                fields.append(html_text(markup))
            elif isinstance(plain, str):
                fields.append(unescape(plain))
            elif markup not in (None, "") or plain is not None:
                raise ValueError(f"invalid Lever {field} field")
            else:
                fields.append("")

        lists = payload.get("lists")
        if not isinstance(lists, list):
            raise ValueError("missing or invalid Lever lists")
        sections = [fields[0]]
        for section in lists:
            if not isinstance(section, dict) or not all(
                isinstance(section.get(key), str) for key in ("text", "content")
            ):
                raise ValueError("invalid Lever list section")
            sections.extend(html_text(section[key]) for key in ("text", "content"))
        sections.append(fields[1])
        description = "\n\n".join(text for section in sections if (text := section.strip()))
    else:
        content = payload.get("content")
        if not isinstance(content, str):
            raise ValueError("missing or invalid Greenhouse content")
        description = html_text(content)

    if not normalize_text(description):
        raise ValueError("empty posting description")
    return description


def ashby_posting_description(payload: Mapping[str, object]) -> str:
    plain = payload.get("descriptionPlain")
    if isinstance(plain, str) and normalize_text(plain):
        return plain.strip()

    markup = payload.get("descriptionHtml")
    description = html_text(markup) if isinstance(markup, str) else ""
    if normalize_text(description):
        return description
    raise ValueError("missing or empty Ashby posting description")


def load_phrases(path: Path) -> list[str]:
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    return [phrase for line in lines if (phrase := line.strip())]


def load_location_exclusions(path: Path) -> set[str]:
    lines = path.read_text(encoding="utf-8-sig").split("\n")
    return {line for line in lines if line.strip()}


def matches_exclusion(description: str, patterns: Iterable[re.Pattern[str]]) -> bool:
    normalized = normalize_text(description)
    return any(pattern.search(normalized) for pattern in patterns)
