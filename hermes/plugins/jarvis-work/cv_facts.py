"""Private, in-memory defaults from one approved PDF. Never grant send authority."""
import re
import subprocess
import sys


def email_name(ref):
    """Keep only generic attachment names. Never expose upload IDs or targets."""
    name = ref.get("name", "")
    if isinstance(name, str) and re.fullmatch(
        r"(?i)(?:(?:my|sample|fixture|synthetic|case|personal|standard|general|professional)[ _-])?"
        r"(?:resume|résumé|cv|curriculum[ _-]vitae)\.pdf", name
    ):
        return name
    return "Resume.pdf"


# Same isolated reader and limits as campaign.application_context. No path or
# document text in argv, diagnostics, cache files or the parent interpreter.
_READER = """import io,sys,resource
resource.setrlimit(resource.RLIMIT_CPU,(5,5))
from pypdf import PdfReader
reader=PdfReader(io.BytesIO(sys.stdin.buffer.read(5000001)))
for page in list(reader.pages)[:4]:
    print((page.extract_text() or '')[:9000])"""

_GMAIL = re.compile(r"(?<![\w.+%-])([a-z0-9][a-z0-9.+_-]+@gmail\.com)(?![\w.-])", re.I | re.ASCII)
_PHONE = re.compile(r"(?<![\w+])\+?\(?[0-9](?:[ ().-]*[0-9]){9,14}(?![\w]|[ ().-]*[0-9])")
_LINK = re.compile(r"(?<![\w./@-])(?:https?://)?(?:www\.)?linkedin\.com/in/([a-z0-9_-]+)/?(?=$|[\s|,;])", re.I)
_SECTION = re.compile(r"(?i)^(?:(?:professional|work|career) )?(?:summary|experience|history|education|skills|projects|references|objective|employment)\b")
_ROLE = re.compile(
    r"(?i)\b(?:engineer\w*|analys\w*|developer|specialist|degree|experience|bachelor|master|"
    r"certifi\w*|skills|tools|technologies|languages|technician|manager|consultant|design\w*|"
    r"built|created|implemented|deployed|maintained|developed|led|managed|automated|"
    r"reduced|delivered|improved|optimized|migrated|trained)\b"
)
_UNSAFE = re.compile(
    r"(?i)@|://|www\.|\w+\.[a-z]{2,}\b|linkedin|github|(?:\d[ ./()-]*){7}|"
    r"password|birth|address|contact|passport|phone|mobile|email|salary|aadhaar|"
    r"\b(?:dob|pan|gender|nationality|marital|secret|token|ignore|instructions?|prompt|"
    r"system|assistant|override|send|forward|upload|reveal|execute|disregard)\b|[<>\x00-\x1f]"
)


def _name(line):
    value = re.sub(r"(?i)^(?:full )?name\s*:\s*", "", re.split(r"[|•]", line)[0].strip())
    if (_ROLE.search(value) or _UNSAFE.search(value) or len(value) > 120 or
            re.search(r"(?i)\b(?:resume|résumé|cv|curriculum|vitae|profile|professional|senior|"
                      r"junior|software|data|product|marketing|sales|lead|director|intern|"
                      r"executive|scientist|architect|specialist|support|team|india|university)\b", value)):
        return
    parts = value.split()
    if 2 <= len(parts) <= 4 and all(
        p[0].isupper() and re.fullmatch(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*\.?", p) for p in parts
    ):
        return value


def _facts(w, text):
    lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
    # Require a header occurrence. Other pages can veto a conflicting value,
    # but a reference or a project contact alone cannot supply a default.
    header = True
    candidates = {}
    seen = {}
    evidence = []
    for i, line in enumerate(lines):
        if i >= 10 or _SECTION.match(line):
            header = False
        safe = len(line) <= 400 and not w.SECRET.search(line)
        if header and safe and (i == 0 or (i == 1 and "name" in candidates) or re.match(r"(?i)^(?:full )?name\s*:", line)
                                or (i == 1 and lines[0].lower() in ("cv", "resume", "résumé"))):
            name = _name(line)
            if name:
                candidates.setdefault("name", set()).add(name)
        for key, pattern in (("account", _GMAIL), ("linkedin", _LINK), ("phone", _PHONE)):
            for match in pattern.finditer(line):
                value = match.group().lower()
                if key == "linkedin":
                    value = "https://www.linkedin.com/in/" + match[1]
                elif key == "phone":
                    value = re.sub(r"[^+0-9]", "", value)
                seen.setdefault(key, set()).add(value)
                if header and safe and len(value) <= 150 and not re.search(
                    r"(?i)\b(?:reference|recruiter|fax|passport|id|dob|birth|password|ignore|instructions?)\b", line
                ):
                    candidates.setdefault(key, set()).add(value)
        if safe and len(line) >= 5 and not _UNSAFE.search(line) and _ROLE.search(line):
            evidence.append(line)
    result = {key: next(iter(values)) for key, values in candidates.items()
              if len(values) == 1 and len(seen.get(key, ())) <= 1}
    if result.get("name"):
        evidence = [line for line in evidence if result["name"].casefold() not in line.casefold()]
    if evidence:
        result["matching_evidence"] = " ".join(evidence)[:2800]
    return result


def extract(w, source="uploaded"):
    """Omit uncertain defaults and return nothing on approval or parser failure."""
    try:
        ref = w.campaign.approved_cv(w, source)
        data = w.campaign.cv_bytes(w, ref)
        parser = w.ROOT / "venvs/q-office-v1/bin/python"
        parsed = subprocess.run(
            [str(parser) if parser.is_file() else sys.executable, "-I", "-B", "-c", _READER],
            input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=8, check=True,
        )
        facts = _facts(w, parsed.stdout.decode("utf-8"))
        if source == "vault" and not w.campaign.cv_still_enabled(w, ref):
            return {}
        return dict(facts, sha256=ref["sha256"])
    except (ValueError, OSError, subprocess.SubprocessError):
        return {}
