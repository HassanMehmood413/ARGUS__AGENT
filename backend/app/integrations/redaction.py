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

No rule matches across a line break (only a PEM block spans lines).  A log
line is one record; a rule that reached into the next line could take that
line's key name for its own value, and the key's secret would then be left
behind (Hypothesis found ``bearer`` at the end of one line followed by
``password: ...`` on the next).  So the gap between a key and its value is
``[ \\t]``, never ``\\s``.
"""

from __future__ import annotations

import re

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

_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    # Authorization: Bearer abc   /   "authorization": "Basic abc"   /   Authorization=abc
    (
        re.compile(
            r"""(?ix)
            ( (?<![\w-]) (?:proxy-)? authorization ["']? [ \t]* [:=] [ \t]* ["']? )
            ( (?:basic|bearer|token|digest|negotiate|apikey) [ \t]+ )?
            [^\s"',;]+
            """
        ),
        rf"\1\2{REDACTED}",
    ),
    # A bearer token quoted outside a header.
    (re.compile(r"(?i)\b(bearer[ \t]+)[A-Za-z0-9._~+/=-]{8,}"), rf"\1{REDACTED}"),
    # scheme://user:password@host
    (
        re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://[^\s/:@]*:)[^\s/@]+(@)"),
        rf"\1{REDACTED}\2",
    ),
    # password=x   "api_key": "x"   DB_PASSWORD: x   token => x
    (
        re.compile(
            rf"""(?ix)
            ( (?<![\w.-]) ["']? [\w.-]*? (?:{_SECRET_WORDS}) [\w.-]* ["']?
              [ \t]* (?:=>|=|:) [ \t]* )
            {_VALUE}
            """
        ),
        rf"\1{REDACTED}",
    ),
    # --password x   -token x
    (
        re.compile(
            rf"""(?ix)
            ( (?<![\w-]) --? [\w-]*? (?:{_SECRET_WORDS}) [\w-]* [ \t]+ )
            {_VALUE}
            """
        ),
        rf"\1{REDACTED}",
    ),
    # Tokens recognisable by their shape alone.
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"), REDACTED),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"), REDACTED),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"), REDACTED),
    (re.compile(r"\bxox[abeprs]-[A-Za-z0-9-]{10,}"), REDACTED),
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), REDACTED),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{35}"), REDACTED),
    (
        re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}"),
        REDACTED,
    ),
    (re.compile(r"(?i)(https://hooks\.slack\.com/services/)[A-Za-z0-9/_-]+"), rf"\1{REDACTED}"),
)


def redact_secrets(text: str) -> str:
    """Return *text* with every recognised secret replaced by ``[REDACTED]``."""
    if not text:
        return text
    text = _PEM_BLOCK.sub(REDACTED, text)
    if "PRIVATE KEY-----" in text:
        text = _PEM_ORPHAN_END.sub(REDACTED, text)
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text
