import base64
import json
import math
import re
from bisect import bisect_left
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from typing import NamedTuple

from rehitch.domain.schemas.events import MediaAttachment
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.services.normalization import read_text_file

# Every repetition has an upper bound, so crafted text cannot make the search slow.
_KNOWN_FORMS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "private-key",
        re.compile(r"-----BEGIN (?:[A-Z]{1,20} ){0,3}PRIVATE KEY-----[\s\S]{1,20000}?-----END (?:[A-Z]{1,20} ){0,3}PRIVATE KEY-----"),
    ),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{40,255})")),
    ("gitlab-token", re.compile(r"\bglpat-[A-Za-z0-9_-]{20,200}")),
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,300}")),
    ("openai-key", re.compile(r"\bsk-(?!ant-)(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,300}")),
    ("google-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}")),
    ("slack-token", re.compile(r"\bxox[abeoprs]-[A-Za-z0-9-]{10,300}|https://hooks\.slack\.com/services/[A-Za-z0-9/]{20,200}")),
    ("stripe-key", re.compile(r"\b[rs]k_live_[0-9A-Za-z]{16,200}")),
    ("package-token", re.compile(r"\b(?:npm_[A-Za-z0-9]{36}|pypi-[A-Za-z0-9_-]{50,300}|hf_[A-Za-z0-9]{30,60})")),
    ("json-web-token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,2000}\.eyJ[A-Za-z0-9_-]{10,4000}\.[A-Za-z0-9_-]{10,2000}")),
    ("url-password", re.compile(r"\b[A-Za-z][A-Za-z0-9+.-]{1,20}://[^\s:/@\"']{0,200}:(?P<value>[^\s/@\"']{3,200})@")),
    ("authorization", re.compile(r"(?i)\b(?:bearer|basic) {1,3}(?P<value>[A-Za-z0-9._~+/=-]{16,4000})")),
    (
        "named-secret",
        re.compile(
            r"(?i)(?:password|passwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key)[A-Za-z0-9_-]{0,30}"
            r"[\\\"']{0,2}\s{0,3}[:=]\s{0,3}[\\\"']{0,2}(?P<value>[^\s\"'\\,;(){}\[\]<>$]{8,500})"
        ),
    ),
)
_ATTRIBUTE_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,99}(?:\.[A-Za-z_][A-Za-z0-9_]{0,99}){1,9}")
_RANDOM_LOOKING_RE = re.compile(r"[A-Za-z0-9+/_-]{32,200}")
_NOT_TEXT = frozenset({"base64_data", "source_sha256", "source_path", "cwd", "session_id", "provenance", "kind"})
_LABEL_RE = re.compile(r"[^A-Za-z0-9_.-]+")


class SecretReport(NamedTuple):

    """

    What a search turned up, as counts that quote no secret.

    """

    found: dict[str, int]
    unclear: int


def _is_plain_value(value: str) -> bool:
    # A setting such as `token: required` or `max_tokens = 200000` names no secret.
    if value.isdigit() or value.startswith(("http://", "https://", "[redacted")) or _ATTRIBUTE_RE.fullmatch(value):
        return True
    return not any(char.isdigit() for char in value) and len(value) < 20


def _looks_random(value: str) -> bool:
    kinds = (any(c.isdigit() for c in value), any(c.isupper() for c in value), any(c.islower() for c in value))
    if not all(kinds):
        return False
    counts = Counter(value)
    return -sum(n / len(value) * math.log2(n / len(value)) for n in counts.values()) > 4.2


class SecretFinder:

    """

    Finds secrets by their exact value, by a known form, by the name in front of them, and by the user's own list.


    Usage
    -----
    Give it the values of the project's `.env` files and the user's own words, then search or redact text.
    ```python
    from rehitch.services.redaction import SecretFinder

    finder = SecretFinder({"API_KEY": "k-123456"}, ["Project Falcon"])
    clean = finder.redact_text("curl -H 'X-Key: k-123456'")
    ```

    """

    def __init__(self, known_values: Mapping[str, str], words: Sequence[str] = ()) -> None:

        """

        Prepare the search.


        Parameters
        ----------
        known_values : Mapping[str, str]
            Secret values of the project by the name of their variable.
        words : Sequence[str]
            The user's own words, or patterns that start with `regex:`.


        Returns
        -------
        None.


        Raises
        ------
        ValueError
            When one of the user's patterns is not a valid regular expression.

        """

        forms: list[tuple[str, re.Pattern[str]]] = []
        for name, value in sorted(known_values.items(), key=lambda item: -len(item[1])):
            spellings = {value, json.dumps(value)[1:-1], json.dumps(value, ensure_ascii=False)[1:-1]}
            label = _LABEL_RE.sub("-", name) or "env"
            forms.append((label, re.compile("|".join(re.escape(one) for one in sorted(spellings, key=len, reverse=True)))))
        for word in words:
            try:
                is_pattern = word.startswith("regex:")
                forms.append(("own-list", re.compile(word[6:] if is_pattern else re.escape(word), 0 if is_pattern else re.IGNORECASE)))
            except re.error as exc:
                raise ValueError(f"`{word}` in the `redact` setting is not a valid pattern: {exc}") from exc
        self._forms = (*forms, *_KNOWN_FORMS)

    def _matches(self, text: str) -> Iterator[tuple[int, int, str]]:
        for label, form in self._forms:
            for match in form.finditer(text):
                group = "value" if "value" in form.groupindex else 0
                start, end = match.span(group)
                if start == end or (label == "named-secret" and _is_plain_value(match.group(group))):
                    continue
                yield start, end, label

    def _spans(self, text: str) -> list[tuple[int, int, str]]:
        spans: list[tuple[int, int, str]] = []
        # The first form that claims a stretch of text names it, and the most certain forms come first.
        for start, end, label in self._matches(text):
            place = bisect_left(spans, (start,))
            is_free = place == 0 or spans[place - 1][1] <= start
            if is_free and (place == len(spans) or end <= spans[place][0]):
                spans.insert(place, (start, end, label))
        return spans

    def redact_text(self, text: str) -> str:

        """

        Put a label in the place of every secret in `text`.


        Parameters
        ----------
        text : str
            Text to clean.


        Returns
        -------
        clean : str
            Text with labels such as `[redacted: github-token]`.


        Raises
        ------
        None.

        """

        pieces: list[str] = []
        cursor = 0
        for start, end, label in self._spans(text):
            pieces += [text[cursor:start], f"[redacted: {label}]"]
            cursor = end
        return "".join([*pieces, text[cursor:]])

    def _redact_file(self, file: dict[str, object]) -> dict[str, object]:
        text = read_text_file(MediaAttachment.model_validate(file))
        if text is None or (clean := self.redact_text(text)) == text:
            return file
        return {**file, "base64_data": base64.b64encode(clean.encode("utf-8")).decode("ascii")}

    def _redact_value(self, value: object, key: str = "") -> object:
        if key in _NOT_TEXT:
            return value
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, dict):
            clean = {name: self._redact_value(item, name) for name, item in value.items()}
            return self._redact_file(clean) if "base64_data" in clean else clean
        if isinstance(value, list):
            return [self._redact_value(item) for item in value]
        return value

    def redact_session(self, session: CanonicalSession) -> CanonicalSession:

        """

        Redact every text of a session, its title, the arguments of its tools, and attached text files included.


        Parameters
        ----------
        session : CanonicalSession
            Session about to leave the machine.


        Returns
        -------
        clean : CanonicalSession
            Same session without the secrets that were found. Paths, IDs, and files that are no text stay as they are.


        Raises
        ------
        None.

        """

        return CanonicalSession.model_validate(self._redact_value(session.model_dump(mode="json")))

    def search(self, texts: Sequence[str]) -> SecretReport:

        """

        Count the different secrets in `texts`.


        Parameters
        ----------
        texts : Sequence[str]
            Everything that would leave the machine.


        Returns
        -------
        report : SecretReport
            Number of different secrets by label, and of other strings that look random.


        Raises
        ------
        None.

        """

        found: set[tuple[str, str]] = set()
        unclear: set[str] = set()
        for text in texts:
            spans = self._spans(text)
            found.update((label, text[start:end]) for start, end, label in spans)
            for match in _RANDOM_LOOKING_RE.finditer(text):
                inside = any(start < match.end() and match.start() < end for start, end, _ in spans)
                if not inside and _looks_random(match.group()):
                    unclear.add(match.group())
        return SecretReport(dict(sorted(Counter(label for label, _ in found).items())), len(unclear))


def session_texts(session: CanonicalSession) -> list[str]:

    """

    Collect every text of a session that `SecretFinder` would redact.


    Parameters
    ----------
    session : CanonicalSession
        Session to look through.


    Returns
    -------
    texts : list[str]
        Texts in the order of the session.


    Raises
    ------
    None.

    """

    texts: list[str] = []
    waiting: list[object] = [session.model_dump(mode="json")]
    while waiting:
        value = waiting.pop()
        if isinstance(value, str):
            texts.append(value)
        elif isinstance(value, dict):
            waiting.extend(item for name, item in value.items() if name not in _NOT_TEXT)
            text = read_text_file(MediaAttachment.model_validate(value)) if "base64_data" in value else None
            texts += [text] if text is not None else []
        elif isinstance(value, list):
            waiting.extend(value)
    return texts
