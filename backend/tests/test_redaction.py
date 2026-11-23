"""Tests for app.integrations.redaction.

Covers each kind of secret the module recognises, what it must leave alone,
and these Hypothesis properties:

- For ANY secret value placed in any of the recognised forms, anywhere in a
  log, the secret is absent from the redacted text.
- Each line is redacted on its own: no rule reaches across a line break.
- Redaction is idempotent: redacting twice equals redacting once.
- A secret that is itself the name of a key (``AUTHORIZATION``, a word with
  ``password`` in it) never survives either; the word after it may be removed
  as well, which leaks nothing.
"""

from __future__ import annotations

import re

import pytest
from hypothesis import assume, given
from hypothesis import settings as h_settings
from hypothesis import strategies as st

from app.integrations import redaction as redaction_module
from app.integrations.redaction import REDACTED, redact_secrets

# ── Examples: what is removed ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("line", "secret"),
    [
        # Authorization headers
        ("Authorization: Bearer abc123def456ghi789", "abc123def456ghi789"),
        ("authorization: Basic dXNlcjpodW50ZXIy", "dXNlcjpodW50ZXIy"),
        ('headers={"Authorization": "Token s3cr3tt0k3nvalue"}', "s3cr3tt0k3nvalue"),
        ("Proxy-Authorization: Basic cHJveHk6cGFzcw==", "cHJveHk6cGFzcw=="),
        ("Authorization=rawcredential999", "rawcredential999"),
        # Bearer token outside a header
        ("sending request with bearer abcDEF123456.ghi-jkl_mno", "abcDEF123456.ghi-jkl_mno"),
        # Credentials in a URL
        ("connecting to postgres://admin:hunter2pass@db.internal:5432/app", "hunter2pass"),
        ("redis://:onlyapassword@cache:6379", "onlyapassword"),
        # key = value in its many spellings
        ("password=hunter2", "hunter2"),
        ("Password: hunter2", "hunter2"),
        ("DB_PASSWORD=p@ssw0rd!", "p@ssw0rd!"),
        ('{"password": "hunter2 with spaces"}', "hunter2 with spaces"),
        ("'api_key': 'k-1234567890'", "k-1234567890"),
        ("apikey=1234567890abcdef", "1234567890abcdef"),
        ("x-api-key: 1234567890abcdef", "1234567890abcdef"),
        ("client_secret => topsecretvalue", "topsecretvalue"),
        ("AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMIK7MDENGbPxRfiCYEXAMPLEKEY", "wJalrXUtnFEMIK"),
        ("GET /callback?token=abc123&state=xyz", "abc123"),
        ("session_id=9f8e7d6c5b4a", "9f8e7d6c5b4a"),
        ("private_key: MIIEvQIBADANBg", "MIIEvQIBADANBg"),
        ("passwd=letmein", "letmein"),
        # Command-line flags
        ("starting with --password hunter2 --verbose", "hunter2"),
        ("mysql -u root --password=hunter2", "hunter2"),
        ("curl --token abcdef123456", "abcdef123456"),
        # Tokens recognised by shape alone
        (
            "using key sk-proj-AbCdEfGhIjKlMnOpQrSt",
            "sk-proj-AbCdEfGhIjKlMnOpQrSt",
        ),
        ("ghp_abcdefghijklmnopqrstuvwxyz0123456789", "ghp_abcdefghijklmnopqrstuvwxyz0123456789"),
        ("github_pat_11ABCDEFG0abcdefghijkl_mnopqrstuvwxyz", "github_pat_11ABCDEFG0abcdefghijkl"),
        ("slack says xoxb-123456789012-abcdefghijkl", "xoxb-123456789012-abcdefghijkl"),
        ("aws id AKIAIOSFODNN7EXAMPLE in use", "AKIAIOSFODNN7EXAMPLE"),
        (
            "maps key AIzaSyA1234567890abcdefghijklmnopqrstuv",
            "AIzaSyA1234567890abcdefghijklmnopqrstuv",
        ),
        (
            "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N",
            "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0",
        ),
        (
            "posting to https://hooks.slack.com/services/T00000000/B00000000/XXXXXXXXXXXXXXXXXXXXXXXX",
            "T00000000/B00000000",
        ),
    ],
)
def test_secret_is_removed(line: str, secret: str) -> None:
    redacted = redact_secrets(line)
    assert secret not in redacted
    assert REDACTED in redacted


def test_key_name_survives_so_the_line_still_makes_sense() -> None:
    assert redact_secrets("DB_PASSWORD=hunter2 retrying") == f"DB_PASSWORD={REDACTED} retrying"
    assert redact_secrets("Authorization: Bearer abc123def") == (
        f"Authorization: Bearer {REDACTED}"
    )
    assert redact_secrets("postgres://admin:hunter2@db:5432/app") == (
        f"postgres://admin:{REDACTED}@db:5432/app"
    )


def test_private_key_block_is_removed_whole() -> None:
    log = (
        "loading key\n"
        "-----BEGIN RSA PRIVATE KEY-----\n"
        "MIIEowIBAAKCAQEAxzJ3l5V0\n"
        "q8fj2nN0vX1YkQ9bT7uJ5rD3\n"
        "-----END RSA PRIVATE KEY-----\n"
        "key loaded\n"
    )
    redacted = redact_secrets(log)
    assert "MIIEowIBAAKCAQEAxzJ3l5V0" not in redacted
    assert "q8fj2nN0vX1YkQ9bT7uJ5rD3" not in redacted
    assert redacted.startswith("loading key\n")
    assert redacted.endswith("key loaded\n")


def test_private_key_cut_off_at_the_end_is_removed() -> None:
    """A log tail can end in the middle of a key."""
    log = "ok\n-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0B\nAQEFAASCBKcwggSj"
    redacted = redact_secrets(log)
    assert "MIIEvQIBADANBgkqhkiG9w0B" not in redacted
    assert "AQEFAASCBKcwggSj" not in redacted


def test_private_key_cut_off_at_the_start_is_removed() -> None:
    """A log tail can begin in the middle of a key."""
    log = "AQEFAASCBKcwggSjAgEAAoIB\nkQ9bT7uJ5rD3\n-----END PRIVATE KEY-----\nstarted\n"
    redacted = redact_secrets(log)
    assert "AQEFAASCBKcwggSjAgEAAoIB" not in redacted
    assert "kQ9bT7uJ5rD3" not in redacted
    assert redacted.endswith("started\n")


def test_several_secrets_on_one_line() -> None:
    line = "user=bob password=hunter2 token=abc123 url=https://x:y1234567@host/"
    redacted = redact_secrets(line)
    for secret in ("hunter2", "abc123", "y1234567"):
        assert secret not in redacted
    assert "user=bob" in redacted


# ── Examples: what is left alone ──────────────────────────────────────────────


@pytest.mark.parametrize(
    "line",
    [
        "",
        "Starting crash-wraith...",
        "FATAL Unrecoverable startup error - exiting with code 1",
        "[2026-10-31 00:04:44] INFO  Loading catalogue into memory (127Mi)",
        "GET /healthz 200 3ms",
        "authorization failed for user bob",
        "the password was rejected",
        'MountVolume.SetUp failed for volume "creds": secret "db-creds" not found',
        'Back-off pulling image "busybox:2.0-cursed"',
        "author: Jane Doe",
        "connected to https://example.com:8443/path",
        "listening on http://0.0.0.0:8080",
    ],
)
def test_ordinary_log_lines_are_unchanged(line: str) -> None:
    assert redact_secrets(line) == line


@pytest.mark.parametrize(
    ("text", "secrets"),
    [
        # Found by Hypothesis: the bearer rule took "postgres" as its token, and
        # the URL rule then no longer saw a URL.
        ("bearer postgres://app:PxJr4yTDpuIM@db:5432/app", ["PxJr4yTDpuIM", "postgres"]),
        # The other order of the same problem.
        ("token=bearer abcdefgh123", ["abcdefgh123"]),
        ("password=bearer abcdefgh123456", ["abcdefgh123456"]),
        ("Authorization: Bearer https://u:hunter2pass@host/x", ["hunter2pass"]),
        ("--token postgres://u:hunter2pass@db", ["hunter2pass"]),
        # Two matches of one rule that overlap: the first value swallows the
        # second header's name.
        ("Authorization=abc123&authorization=def456ghi", ["abc123", "def456ghi"]),
        ("Authorization: Bearer X=authorization: Basic c2VjcmV0", ["c2VjcmV0"]),
    ],
)
def test_no_rule_hides_a_secret_from_another(text: str, secrets: list[str]) -> None:
    redacted = redact_secrets(text)
    for secret in secrets:
        assert secret not in redacted


@pytest.mark.parametrize(
    "first_line",
    [
        "bearer",  # the case Hypothesis found
        "sending it as bearer",
        "Authorization:",
        "Authorization: Bearer",
        '"authorization": "',
        "password:",
        "api_key =",
        "token =>",
        "--token",
        "-password",
    ],
)
def test_a_rule_never_reaches_into_the_next_line(first_line: str) -> None:
    """Had it, it would take the next line's key name for its value, and the
    secret after that key would be left in the log."""
    log = f"{first_line}\npassword: hunter2secret\napi_key=k1234567890"
    redacted = redact_secrets(log)

    assert "hunter2secret" not in redacted
    assert "k1234567890" not in redacted
    assert redacted.splitlines()[1:] == ["password: [REDACTED]", "api_key=[REDACTED]"]


# ── Properties ────────────────────────────────────────────────────────────────

# A secret: a single word of characters that occur in real credentials.
_secret = st.text(
    alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=_-.~!@#$%^*",
    min_size=8,
    max_size=48,
).filter(lambda s: s[0].isalnum() and s[-1].isalnum())

# A secret made only of letters and digits: usable inside every form below.
_plain_secret = st.text(
    alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789",
    min_size=12,
    max_size=48,
)

# A secret that the rules would read as the NAME of a key when a separator
# follows it: the header name itself, or any word with a secret word in it.
_KEY_LIKE = re.compile(rf"(?i)\Aauthorization\Z|{redaction_module._SECRET_WORDS}")

# A plain secret that is not also a key name.
_ordinary_secret = _plain_secret.filter(lambda s: _KEY_LIKE.search(s) is None)

_ALNUM = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"

# A secret that IS a key name, long enough for every form.
_key_like_secret = st.sampled_from(["AUTHORIZATION", "Authorization", "authorization"]) | (
    st.tuples(
        st.text(alphabet=_ALNUM, max_size=4),
        st.sampled_from(["password", "PASSWORD", "Token", "secret", "apikey", "pwd", "Credential"]),
        st.text(alphabet=_ALNUM, min_size=9, max_size=16),
    ).map("".join)
)

_filler = st.text(alphabet="abcdefghijklmnopqrstuvwxyz \n", max_size=60)

_key_names = st.sampled_from(
    [
        "password",
        "PASSWORD",
        "db_password",
        "DbPassword",
        "passwd",
        "pwd",
        "secret",
        "client_secret",
        "token",
        "auth_token",
        "api_key",
        "apikey",
        "api-key",
        "access_key",
        "private_key",
        "credential",
        "session_id",
    ]
)
_separators = st.sampled_from(["=", ": ", " = ", ":", " => ", '": "', "='", '="'])

_forms = st.sampled_from(
    [
        "Authorization: Bearer {s}",
        "authorization: Basic {s}",
        '"Authorization": "Bearer {s}"',
        "Authorization: {s}",
        "bearer {s}",
        "https://user:{s}@example.com/path",
        "postgres://app:{s}@db:5432/app",
        "--password {s}",
        "--api-key={s}",
        "sk-{s}{s}",
        "ghp_{s}{s}",
    ]
)


# How the two properties below are stated.  "The secret is not in the output"
# is the obvious check, but it fails for the wrong reason whenever a generated
# secret happens to occur in the text that is kept on purpose (Hypothesis
# found the secret "Authorizatio" inside the header name "Authorization").
# The properties therefore say something stronger and free of coincidence:
# the redacted text is the same whatever the secret was.  A text that does not
# depend on the secret cannot contain it, in whole or in part.


@h_settings(max_examples=300, deadline=None)
@given(
    before=_filler,
    after=_filler,
    key=_key_names,
    separator=_separators,
    secret=_secret,
    other=_secret,
)
def test_any_secret_after_a_secret_key_is_removed(
    before: str, after: str, key: str, separator: str, secret: str, other: str
) -> None:
    """For ANY value given to a key that names a secret, the redacted log does not
    depend on the value."""
    quote = separator[-1] if separator[-1] in "\"'" else ""
    assume(quote == "" or (quote not in secret and quote not in other))
    assume(secret != other)

    def log(value: str) -> str:
        return f"{before}\n{key}{separator}{value}{quote}\n{after}"

    redacted = redact_secrets(log(secret))
    assert redacted == redact_secrets(log(other))
    assert REDACTED in redacted


@h_settings(max_examples=300, deadline=None)
@given(before=_filler, after=_filler, form=_forms, secret=_plain_secret, other=_plain_secret)
def test_any_secret_in_a_known_form_is_removed(
    before: str, after: str, form: str, secret: str, other: str
) -> None:
    """For ANY secret in a header, a URL, a flag or a known token shape, the redacted
    log does not depend on the secret."""
    assume(secret != other)

    def log(value: str) -> str:
        return f"{before} {form.format(s=value)} {after}"

    redacted = redact_secrets(log(secret))
    assert redacted == redact_secrets(log(other))
    assert REDACTED in redacted


@h_settings(max_examples=300, deadline=None)
@given(
    first=_forms,
    second=_forms,
    # The separators of real logs.  Two secrets glued together with nothing in
    # between are one word to every rule.
    joint=st.sampled_from([" ", "	", "=", ": ", "&", ", ", "; ", " | "]),
    secret=_ordinary_secret,
    other=_ordinary_secret,
    third=_ordinary_secret,
    fourth=_ordinary_secret,
)
def test_two_secrets_side_by_side_are_both_removed(
    first: str, second: str, joint: str, secret: str, other: str, third: str, fourth: str
) -> None:
    """For ANY two known forms written next to each other, the redacted text does
    not depend on either secret: neither rule hides the other's secret.

    Secrets that are themselves key names are left to the next test: such a
    secret, followed by a separator, makes the word after it look like its
    value, so that word is removed too and the text does depend on the secret.
    (Hypothesis found ``Authorization: Bearer AUTHORIZATION: Authorization: ...``.)
    """

    def log(a: str, b: str) -> str:
        return f"{first.format(s=a)}{joint}{second.format(s=b)}"

    assert redact_secrets(log(secret, other)) == redact_secrets(log(third, fourth))


@h_settings(max_examples=400, deadline=None)
@given(
    first=_forms,
    second=_forms,
    joint=st.sampled_from([" ", "	", "=", ": ", "&", ", ", "; ", " | "]),
    secret=_key_like_secret,
    other=_key_like_secret | _plain_secret,
)
def test_a_secret_that_is_a_key_name_never_survives(
    first: str, second: str, joint: str, secret: str, other: str
) -> None:
    """A secret that reads like a key name is removed like any other.  Too much
    may go with it (the word after it), never too little: each secret occurs in
    the result at most as often as the fixed text around the secrets has it."""
    redacted = redact_secrets(f"{first.format(s=secret)}{joint}{second.format(s=other)}")
    fixed = f"{first.format(s='')}{joint}{second.format(s='')}"

    for value in (secret, other):
        assert redacted.count(value) <= fixed.count(value), redacted


# Lines that end in the start of a rule, lines with a secret, and random text.
_line = st.one_of(
    st.text(
        alphabet=st.characters(codec="utf-8", exclude_categories=("Cs",), exclude_characters="\n"),
        max_size=40,
    ),
    st.sampled_from(
        [
            "bearer",
            "Authorization:",
            "Authorization: Bearer",
            "password:",
            'api_key = "',
            "token =>",
            "--token",
            "-pwd",
            "",
        ]
    ),
    st.builds(lambda key, sep, value: f"{key}{sep}{value}", _key_names, _separators, _secret),
    st.builds(lambda form, value: form.format(s=value), _forms, _plain_secret),
)


@h_settings(max_examples=300, deadline=None)
@given(lines=st.lists(_line, min_size=2, max_size=5))
def test_each_line_is_redacted_on_its_own(lines: list[str]) -> None:
    """Redacting a log equals redacting each of its lines alone: no rule reaches
    across a line break.  (PEM blocks span lines on purpose and are left out.)"""
    assume(all("-----" not in line for line in lines))
    assert redact_secrets("\n".join(lines)) == "\n".join(redact_secrets(line) for line in lines)


@h_settings(max_examples=200, deadline=None)
@given(
    text=st.text(alphabet=st.characters(codec="utf-8", exclude_categories=("Cs",)), max_size=300),
    form=_forms,
    key=_key_names,
    secret=_plain_secret,
)
def test_redaction_is_idempotent(text: str, form: str, key: str, secret: str) -> None:
    """Redacting twice gives the same text as redacting once, for any input."""
    log = f"{text}\n{form.format(s=secret)}\n{key}={secret}\n{text}"
    once = redact_secrets(log)
    assert redact_secrets(once) == once
