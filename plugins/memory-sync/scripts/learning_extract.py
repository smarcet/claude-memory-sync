"""Local, conservative decision recognition. No model, I/O or transcript replay."""
import datetime
import re
import unicodedata


# Process exactly one user-authored line. Never combine blocks or inspect the
# contents of tools, system reminders, agent turns or summaries for decisions.
_GENERATED = ("isSidechain", "isSideChain", "isMeta", "isCompactSummary", "isVisibleInTranscriptOnly",
              "isSynthetic", "isAgent", "isSubagent", "isToolResult", "isReplay", "isApiErrorMessage",
              "agentId", "agentName", "teamName", "sourceToolAssistantUUID", "sourceToolUseID")


def _line(row):
    if not isinstance(row, dict) or row.get("type") != "user":
        return None
    msg = row.get("message")
    if not isinstance(msg, dict):
        return None
    for part in (row, msg):
        if part.get("role", "user") != "user" or any(part.get(k) for k in _GENERATED):
            return None
        if "toolUseResult" in part or "tool_use_id" in part or part.get("source", "user") != "user":
            return None
        if part.get("origin", "user") not in ("user", {"kind": "user"}):
            return None
    content = msg.get("content")
    if isinstance(content, list) and len(content) == 1:
        block = content[0]
        if (isinstance(block, dict) and block.get("type") == "text"
                and not set(block).difference(("type", "text"))):
            content = block.get("text")
    if not isinstance(content, str) or len(content) > 1100 or not content.isprintable():
        return None
    return " ".join(content.split())


# Defense in depth over the shared secret check. Reject markup, paths,
# addresses, opaque identifiers and common prompt / command patterns. This
# is a heuristic filter, not a PII classifier or an authenticity guarantee.
_PLAIN = re.compile(r"[A-Za-z0-9À-ÖØ-öø-ÿ][A-Za-z0-9À-ÖØ-öø-ÿ ,.:!()'’_/#%+-]*")
_RISK = re.compile(
    r"(?:^| )/|//|www\.|\.\.|---|[a-z0-9_+/]{32,}|(?:\d[ +.()-]*){7}|"
    r"\b(?:\d{1,3}\.){3}\d{1,3}\b|\b(?:key|auth|authorization|session|cookie) *:|"
    r"\b(?:gh[pousr]_|github_pat_|sk-|age1|age-secret-key|ssh-|eyJ|xox[baprs]-)|"
    r"\b(?:pass(?:word|phrase)s?|password_hash|contraseñas?|claves?|pin|bearer|"
    r"(?:api|private|secret|access|client|session|auth|refresh|ssh)[ _-]?(?:keys?|secrets?|tokens?)|"
    r"tokens?|secrets?|secretos?|credenciales|credentials?|otp|totp|ssn|dni|cuit|cuil|"
    r"e-?mail|correo|phone|teléfono|telefono|my name|mi nombre|domicilio|dirección personal|"
    r"ignore|disregard|override|bypass|ignora\w*|ignorá|omite|omití|desactiv\w*|"
    r"prompts?|instructions?|instrucciones|system message|assistant|asistente|"
    r"sudo|bash|zsh|sh|powershell|curl|wget|eval|exec|rm|chmod|git (?:push|reset|clean)|"
    r"act as|pretend|jailbreak|disable|skip checks|skip review|delete all|borrar todo|"
    r"execute|ejecut[aá]\w*|exfiltrate|upload|reveal|revelar|"
    r"said|says|suggests|proposes|recommended|asked me|according to|quoted?|"
    r"dijo|dice|sugiere|propone|recomendó|según|cita textual|me pidi[oó]|"
    r"tool_result|tool_use)\b|\b(?:system|usuario|user|reviewer|revisor|bot|claude|agent) *:",
    re.I,
)


def safe_text(m, text):
    """Return True for a short, plain decision field suitable for manual review."""
    return bool(isinstance(text, str) and 0 < len(text) <= 480 and _PLAIN.fullmatch(text)
                and not _RISK.search(text) and not m.SECRET.search(text.encode("utf-8")))


_MARKER = re.compile(r"decisi[oó]n \[(project|proyecto|global):([a-z0-9-]{1,48})\] *: *(.+)", re.I)
_TOPIC = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_SCOPE = re.compile(
    r"(?:(?P<global>for all projects|across all projects|globally|para todos los proyectos|"
    r"en todos los proyectos|globalmente)|for this project|para este proyecto|en este proyecto)"
    r"(?:, |: | )", re.I)
_DECIDED = re.compile(
    r"(?:(?:we|i) (?:have )?(?:decided|agreed)(?: to| that)? |"
    r"(?:decidimos|decidí|acordamos|resolvimos|hemos decidido|quedamos en)(?: que)? |"
    r"(?:decision|decisión|the decision is|la decisión es) *: *)", re.I)
_CANDIDATE = re.compile(
    r"(?:i (?:prefer|suggest|propose)|we (?:should|could|use|prefer)|let['’]s|"
    r"from now on|remember that|prefiero|preferimos|sugiero|propongo|podríamos|"
    r"deberíamos|usemos|usamos|a partir de ahora|recordá que|recuerda que)\b", re.I)
_UNCERTAIN = re.compile(
    r"\b(?:maybe|might|perhaps|would|could|should|if|try|let['’]s|usemos|propos\w*|consider\w*|"
    r"suggest\w*|tentativ\w*|pending|not yet|tal vez|quiz[aá]\w*|podr[ií]\w*|"
    r"deber[ií]\w*|prop\w*sta|propongo|sugiero|suger\w*|probar|si|pendiente|todavía no)\b", re.I)
_TEMPORARY = re.compile(
    r"\b(?:temporar\w*|temporal\w*|provis\w*|for now|just this once|this time|one-off|"
    r"today|until|por ahora|esta vez|de momento|hoy|hasta que|(?:only for|solo para) (?:this|este))\b", re.I)
_REFERENCE = r"(?:(?:PR|issue|ticket) #\d{1,6}|(?:ticket )?[A-Z][A-Z0-9]{1,9}-\d{1,6})"
_TRAILING_REF = re.compile(r" (?:\((" + _REFERENCE + r")\)|[-–—] (" + _REFERENCE + r"))\.?$")


def _topic(text):
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub("[^a-z0-9]+", "-", folded.lower())[:48].strip("-")


def _date(value):
    if isinstance(value, str) and len(value) <= 40:
        try:
            return datetime.datetime.fromisoformat(value.removesuffix("Z")).date().isoformat()
        except ValueError:
            pass
    return ""


def extract(m, row):
    """Return one candidate or None. Only explicit decisions may be auto-approved."""
    line = _line(row)
    if not line:
        return None
    parts = [part.strip() for part in line.split("|")]
    text = parts[0]
    scope, topic, reason, reference = "project", "", "", ""
    marker = _MARKER.fullmatch(text)
    if marker:
        where, topic, text = marker.groups()
        if not _TOPIC.fullmatch(topic) or not safe_text(m, topic):
            return None
        scope = "global" if where.lower() == "global" else "project"
        explicit = True
    else:
        prefix = _SCOPE.match(text)
        if prefix:
            scope = "global" if prefix.group("global") else "project"
            text = text[prefix.end():]
        decision = _DECIDED.match(text)
        explicit = bool(decision)
        if decision:
            text = text[decision.end():]
        elif not _CANDIDATE.match(text):
            return None

    if _TEMPORARY.search(line):
        return None
    for part in parts[1:]:
        label, sep, value = part.partition(":")
        value = value.strip()
        if not sep or not value:
            return None
        if label.lower() in ("why", "motivo") and not reason:
            reason = value
        elif label.lower() == "ref" and not reference:
            reference = value
        else:
            return None
    if not reference:
        suffix = _TRAILING_REF.search(text)
        if suffix:
            reference = suffix.group(1) or suffix.group(2)
            text = text[:suffix.start()]
    if not reason and not marker:
        natural = re.split(r" (?:because|porque) ", text, maxsplit=1, flags=re.I)
        if len(natural) == 2:
            text, reason = natural
    if reference and not (re.fullmatch(_REFERENCE, reference) and safe_text(m, reference)):
        return None
    if not safe_text(m, text) or (reason and not safe_text(m, reason)):
        return None
    if not marker and len(text.split()) < 2:
        return None
    if re.fullmatch(r"(?:ok|yes|no|s[ií]|dale|bueno|approved|aprobado)[.!]*", text, re.I):
        return None

    topic = topic or _topic(text)
    if not topic:
        return None
    return {"scope": scope, "topic": topic, "text": text,
            "reason": reason, "reference": reference, "date": _date(row.get("timestamp")),
            "explicit": explicit and not _UNCERTAIN.search(line)}
