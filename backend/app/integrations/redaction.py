"""Remove secrets from text that came out of a cluster.

Container logs and event messages are written by the applications Argus
watches, so they can contain anything, including credentials.  Everything that
ends up in the evidence passes through ``redact_secrets`` first: evidence is
stored, shown in the dashboard and sent to the LLM.

What is recognised
------------------
- ``Authorization`` headers and bearer tokens.
- Credentials inside a URL (``scheme://user:password@host``).
- Values of keys whose name says they are secret: ``password=...``,
  ``"api_key": "..."``, ``DB_PASSWORD: ...``, ``--token ...`` and the like.
  The value is a single word, or a quoted string.
- Tokens with a well-known shape, wherever they appear: OpenAI-style ``sk-``
  keys, GitHub, Slack, AWS and Google keys, JSON Web Tokens.
- PEM private key blocks.

Each secret is replaced by ``[REDACTED]``; the key or header name stays, so
the line still says what was there.  Redacting too much is acceptable,
letting a secret through is not.  The function is idempotent.

The rules do not see each other's work: each finds its secrets in the
original text, and everything found is replaced at once.  Applied one after
the other, a rule could redact the context another one needs (Hypothesis found
``bearer postgres://app:<password>@db``: the bearer rule took ``postgres`` as
its token, after which the URL rule no longer saw a URL).

No rule matches across a line break (only a PEM block spans lines).  A log
line is one record; a rule that reached into the next line could take that
line's key name for its own value, and the key's secret would then be left
behind (Hypothesis found ``bearer`` at the end of one line followed by
``password: ...`` on the next).  So the gap between a key and its value is
``[ \\t]``, never ``\\s``.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

REDACTED = "[REDACTED]"

# Key names that mark their value as secret.  Matched anywhere inside a key,
# so DB_PASSWORD, clientSecret and x-api-key are all covered.
_SECRET_WORDS = (
    r"password|passwd|passphrase|pwd|secret|token|credential|"
    r"api[_-]?key|access[_-]?key|private[_-]?key|session[_-]?id"
)

# A value: a double- or single-quoted string, or one unquoted word.
_VALUE = r"""(?:"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|[^\s,;&"'<>]+)"""

_PEM_BLOCK = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?"
    r"(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)",
    re.DOTALL,
)
# The end of a key whose beginning was cut off (the text is a log tail).
_PEM_ORPHAN_END = re.compile(r"\A.*-----END [A-Z0-9 ]*PRIVATE KEY-----", re.DOTALL)

# Each rule marks the secret with the group "secret"; the text around it is
# context and stays.
_RULES: tuple[re.Pattern[str], ...] = (
    # Authorization: Bearer abc   /   "authorization": "Basic abc"   /   Authorization=abc
    re.compile(
        r"""(?ix)
        (?<![\w-]) (?:proxy-)? authorization ["']? [ \t]* [:=] [ \t]* ["']?
        (?: (?:basic|bearer|token|digest|negotiate|apikey) [ \t]+ )?
        (?P<secret> [^\s"',;]+ )
        """
    ),
    # A bearer token quoted outside a header.
    re.compile(r"(?i)\bbearer[ \t]+(?P<secret>[A-Za-z0-9._~+/=-]{8,})"),
    # scheme://user:password@host
    re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s/:@]*:(?P<secret>[^\s/@]+)@"),
    # password=x   "api_key": "x"   DB_PASSWORD: x   token => x
    re.compile(
        rf"""(?ix)
        (?<![\w.-]) ["']? [\w.-]*? (?:{_SECRET_WORDS}) [\w.-]* ["']?
        [ \t]* (?:=>|=|:) [ \t]*
        (?P<secret> {_VALUE} )
        """
    ),
    # --password x   -token x
    re.compile(
        rf"""(?ix)
        (?<![\w-]) --? [\w-]*? (?:{_SECRET_WORDS}) [\w-]* [ \t]+
        (?P<secret> {_VALUE} )
        """
    ),
    # Tokens recognisable by their shape alone.
    re.compile(r"(?P<secret>\bsk-[A-Za-z0-9_-]{20,})"),
    re.compile(r"(?P<secret>\bgh[pousr]_[A-Za-z0-9]{20,})"),
    re.compile(r"(?P<secret>\bgithub_pat_[A-Za-z0-9_]{20,})"),
    re.compile(r"(?P<secret>\bxox[abeprs]-[A-Za-z0-9-]{10,})"),
    re.compile(r"(?P<secret>\b(?:AKIA|ASIA)[0-9A-Z]{16}\b)"),
    re.compile(r"(?P<secret>\bAIza[0-9A-Za-z_-]{35})"),
    re.compile(r"(?P<secret>\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,})"),
    re.compile(r"(?i)https://hooks\.slack\.com/services/(?P<secret>[A-Za-z0-9/_-]+)"),
)


def _all_matches(pattern: re.Pattern[str], text: str) -> Iterator[re.Match[str]]:
    """Every match of *pattern*, overlapping ones included.

    ``finditer`` skips a match that starts inside the previous one, so in
    ``Authorization=abc&authorization=def`` the first value would hide the
    second header.  Searching again from just after each match's start finds
    both; a lookbehind still sees the text before the search position.
    """
    position = 0
    while (match := pattern.search(text, position)) is not None:
        yield match
        position = match.start() + 1


def _secret_spans(text: str) -> list[tuple[int, int]]:
    """Every secret every rule finds in *text*, merged where they overlap or touch."""
    spans = sorted(
        match.span("secret") for pattern in _RULES for match in _all_matches(pattern, text)
    )
    merged: list[tuple[int, int]] = []
    for begin, end in spans:
        if merged and begin <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((begin, end))
    return merged


def redact_secrets(text: str) -> str:
    """Return *text* with every recognised secret replaced by ``[REDACTED]``.

    Every rule looks at the same, original text, and what they find is
    replaced in one go.  No rule can therefore hide a secret from another by
    redacting the context that rule needs: ``bearer postgres://app:pw@db``
    loses both the "token" and the password, whichever rule saw what.
    """
    if not text:
        return text
    text = _PEM_BLOCK.sub(REDACTED, text)
    if "PRIVATE KEY-----" in text:
        text = _PEM_ORPHAN_END.sub(REDACTED, text)
    parts: list[str] = []
    position = 0
    for begin, end in _secret_spans(text):
        parts.append(text[position:begin])
        parts.append(REDACTED)
        position = end
    parts.append(text[position:])
    return "".join(parts)
