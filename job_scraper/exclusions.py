"""Parse job descriptions and match exclusion phrases."""

import re
import unicodedata
from html import unescape
from html.parser import HTMLParser


HTML_BREAKS = set(
    "address article blockquote br dd div dl dt h1 h2 h3 h4 h5 h6 hr li ol p "
    "pre section table tbody td th thead tr ul".split()
)
HTML_TAG = re.compile(r"</?[a-z][^>]*>", re.I)


class DescriptionText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in HTML_BREAKS:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in HTML_BREAKS:
            self.parts.append(" ")

    def handle_data(self, data):
        self.parts.append(data)


def html_text(value):
    if not HTML_TAG.search(value):
        decoded = unescape(value)
        if HTML_TAG.search(decoded):
            value = decoded
    parser = DescriptionText()
    parser.feed(value)
    parser.close()
    return "".join(parser.parts)


def normalize_text(value):
    value = "".join(char for char in value if unicodedata.category(char) != "Cf")
    value = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"\s*:\s*", ":", " ".join(value.split()))


def exclusion_patterns(phrases):
    patterns = []
    for phrase in phrases:
        normalized = normalize_text(phrase)
        if normalized:
            patterns.append(re.compile(rf"(?<!\w){re.escape(normalized)}(?!\w)"))
    return patterns


def posting_description(payload, host, job_id):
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
        description = " ".join(sections)
    else:
        content = payload.get("content")
        if not isinstance(content, str):
            raise ValueError("missing or invalid Greenhouse content")
        description = html_text(content)

    normalized = normalize_text(description)
    if not normalized:
        raise ValueError("empty posting description")
    return normalized


def load_phrases(path):
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    return [phrase for line in lines if (phrase := line.strip())]


def load_location_exclusions(path):
    lines = path.read_text(encoding="utf-8-sig").split("\n")
    return {line for line in lines if line.strip()}


def matches_exclusion(description, patterns):
    return any(pattern.search(description) for pattern in patterns)
