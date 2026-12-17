"""Owner-selected, non-sensitive research summaries. All prose is untrusted data.

No discovery, I/O or execution. The caller must check each evidence dependency
and its audience. A well-formed finding does not verify its claims.
"""
import re
import unicodedata

from ecosystem.core import require

FORMAT = "pos.finding/1"
_FIXED = dict(schema=FORMAT, audience="owner-private", verification="candidate", executable=False)
_LIMITS = dict(title=100, statement=480, conditions=240, limits=240, next=240)
_FIELDS = {"kind", "evidence", *_LIMITS}
_KINDS = ("conclusion", "counterexample", "method", "question")

# A backstop for obvious accidental pastes, not permission to submit raw material.
# Screen compatibility forms but preserve distinctions such as x² vs x2 in prose.
_BLOCKED = re.compile(
    r"[/\\@{}`]|[⁄∕]|(?:https?|ftp|file|mailto|data|javascript):|www\."
    r"|[a-z0-9-]+[.。][a-z]{2,}\b|(?:\d{1,3}\.){3}\d{1,3}|<[a-z!][^>]*>"
    r"|(?<![\d.])(?:\d[ ()+-]*){8}\d|[a-z0-9_+=-]{32,}"
    r"|password|passwd|secret|bearer|token|authorization|cookie|credential|passphrase"
    r"|(?:api|private|access)[ _-]?key|(?:pwd|pin)\s*[:=]|gh[pousr]_|github_pat_|sk-[a-z0-9_-]{8,}"
    r"|(?:akia|asia)[a-z0-9]{16}|xox[baprs]-|glpat-"
    r"|android|customer|enterprise|confidential|direct message|chat log|raw (?:log|media|history)"
    r"|密码|口令|私钥|密钥|秘钥|凭证|令牌|验证码|身份证|手机号|电话|微信|银行卡|邮箱|住址"
    r"|安卓|客户|企业|公司|私信|聊天记录|完整日志|原始(?:日志|媒体|会话|历史)",
    re.IGNORECASE | re.ASCII,
)


def _text(value, limit):
    require(type(value) is str and 0 < len(value) <= limit and
            all(c.isprintable() or unicodedata.category(c) == "Zs" for c in value),
            "expected bounded single-line finding text", 4)
    text = " ".join(unicodedata.normalize("NFC", value).split())
    check = unicodedata.normalize("NFKC", text)
    require(len(text) <= limit and any(c.isalnum() for c in text) and not _BLOCKED.search(check),
            "expected a non-sensitive finding summary without paths or links", 4)
    return text


def checked_title(value):
    return _text(value, _LIMITS["title"])


def capture(data: dict) -> dict:
    """Accept only the seven explicit input fields of a curated candidate."""
    require(type(data) is dict and data.keys() == _FIELDS, "unexpected finding fields", 4)
    kind, evidence = data["kind"], data["evidence"]
    require(type(kind) is str and kind in _KINDS, "invalid finding kind", 4)
    require(type(evidence) is list and 1 <= len(evidence) <= 4 and
            all(type(sha) is str and re.fullmatch("[0-9a-f]{64}", sha) for sha in evidence) and
            len(set(evidence)) == len(evidence), "expected distinct evidence file digests", 4)
    fields = {key: _text(data[key], limit) for key, limit in _LIMITS.items()}
    return dict(_FIXED, kind=kind, evidence=evidence.copy(), **fields)


def inspect_asset(payload: dict) -> dict:
    """Reject noncanonical stored text and attempts to upgrade a candidate."""
    require(type(payload) is dict and payload.keys() == _FIELDS | _FIXED.keys(),
            "unexpected stored finding fields", 4)
    checked = capture({key: payload[key] for key in _FIELDS})
    require(payload["executable"] is False and checked == payload, "invalid stored finding", 4)
    return checked
