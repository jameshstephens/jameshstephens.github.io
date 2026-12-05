#!/usr/bin/env python3
"""Track new arXiv papers in chosen math areas and whether their full text mentions AI.

Pipeline (all state lives in _tracker/state.json, which Jekyll does not publish):

  harvest  Pull paper metadata from arXiv's OAI-PMH feed (one set per tracked area,
           cross-lists included) and record every paper whose first version was
           submitted on or after START_DATE.
  scan     Download each unscanned paper's source (LaTeX, or the PDF for PDF-only
           submissions), extract text, and look for mentions of AI models/tools.
           Newest papers are scanned first. Polite rate: one request per 3 seconds.
  build    Write the compact file the web page reads (assets/arxiv-tracker/data.json).

Typical daily run:  python3 _tracker/arxiv_tracker.py harvest scan build --max-minutes 300
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_PATH = os.path.join(ROOT, "_tracker", "state.json")
OUT_PATH = os.path.join(ROOT, "assets", "arxiv-tracker", "data.json")

# Areas to track. Each is an arXiv category; its OAI set includes cross-listed papers.
AREAS = ["math.PR"]
START_DATE = "2025-01-01"

OAI_URL = "https://oaipmh.arxiv.org/oai"
SRC_URL = "https://export.arxiv.org/src/{id}"
USER_AGENT = "arxiv-math-ai-tracker/1.0 (personal research website; polite rate-limited client)"
REQUEST_GAP = 3.0  # seconds between requests to arXiv
MAX_SOURCE_BYTES = 60 * 1024 * 1024
MAX_TEXT_CHARS = 4_000_000

NS = {"o": "http://www.openarchives.org/OAI/2.0/", "r": "http://arxiv.org/OAI/arXivRaw/"}

# --------------------------------------------------------------------------------------
# AI-mention detection
# --------------------------------------------------------------------------------------

# Words that make an ambiguous name (Claude, Gemini, Grok, ...) count as an AI mention when
# they appear within CONTEXT_CHARS of it. "Claude" alone is far too often a mathematician.
AI_CONTEXT = re.compile(
    r"\b(?:AI|A\.I\.|LLMs?|language models?|chat ?bots?|assistants?|Anthropic|OpenAI|"
    r"Google|DeepMind|xAI|Moonshot|Mistral AI|Harmonic|prompt(?:s|ed|ing)?|"
    r"artificial intelligence|generative)\b",
    re.I,
)
CONTEXT_CHARS = 200

# (family, compiled pattern, needs_context)
PATTERNS: list[tuple[str, re.Pattern, bool]] = []


def _p(family: str, pattern: str, flags: int = 0, context: bool = False) -> None:
    PATTERNS.append((family, re.compile(pattern, flags), context))


CLAUDE_BARE = r"\bClaude\b(?!\s+(?!Opus|Sonnet|Haiku|Code|Fable|Instant|AI\b)[A-Z][a-z])"

# OpenAI
_p("openai", r"\bChat[- ]?GPT\b", re.I)
_p("openai", r"\bGPT[- ]?(?:[2-9](?:\.\d+)?|4o|4\.1|4\.5|5(?:\.\d)?)(?:[- ](?:mini|nano|pro|turbo|Pro|Thinking|Codex))?\b")
_p("openai", r"\bOpenAI\b")
_p("openai", r"\b(?:o1|o3|o4-mini)(?:[- ](?:mini|pro|high))?\b", context=True)
_p("openai", r"\bCodex\b", context=True)
# Anthropic
_p("anthropic", r"\bAnthropic\b")
_p("anthropic", r"\bClaude(?:\.ai|[- ](?:\d(?:\.\d+)?|Opus|Sonnet|Haiku|Code|Instant))\b")
_p("anthropic", CLAUDE_BARE, context=True)
# Google / DeepMind
_p("google", r"\bGemini[- ](?:\d(?:\.\d+)?|Pro|Ultra|Flash|Deep ?Think|Advanced)\b")
_p("google", r"\bGemini\b", context=True)
_p("google", r"\bAlpha(?:Proof|Evolve|Geometry|Tensor|Zero)\b")
_p("google", r"\bFunSearch\b")
_p("google", r"\bDeep ?Think\b", context=True)
_p("google", r"\bBard\b", context=True)
# Other named models and tools
_p("other", r"\bDeep[Ss]eek\b")
_p("other", r"\bQwen\d*\b")
_p("other", r"\bLLaMA\b|\bLlama[- ]?\d")
_p("other", r"\bGrok(?:[- ]\d)?\b", context=True)
_p("other", r"\bKimi\b", context=True)
_p("other", r"\bMistral\b", context=True)
_p("other", r"\bAristotle\b", context=True)
_p("other", r"\bGitHub Copilot\b|\bCopilot\b", context=True)
_p("other", r"\bPerplexity(?: AI)?\b", context=True)
# Generic AI / LLM language
_p("generic", r"\blarge[- ]language[- ]models?\b", re.I)
_p("generic", r"\bLLMs?\b")
_p("generic", r"\blanguage models?\b", re.I)
_p("generic", r"\bgenerative (?:AI|artificial intelligence)\b", re.I)
_p("generic", r"\bartificial intelligence\b", re.I)
_p("generic", r"\bchat ?bots?\b", re.I)
_p("generic", r"\bAI\b|\bA\.I\.")

FAMILIES = ["openai", "anthropic", "google", "other", "generic"]

# Venue names that contain "Artificial Intelligence" but say nothing about a paper's own AI use.
VENUES = re.compile(
    r"(?:Conference|Journal|Proceedings|Association|Advances|Workshop|Symposium)\s+(?:on|of|for|in)\s+"
    r"(?:the\s+)?(?:Advancement\s+of\s+)?Artificial\s+Intelligence(?:\s+Research)?|"
    r"Artificial\s+Intelligence\s+and\s+Statistics|Uncertainty\s+in\s+Artificial\s+Intelligence|"
    r"Artificial\s+Intelligence\s+Research|\bAISTATS\b|\bAAAI\b|\bIJCAI\b",
    re.I,
)

# --- Classifying what the paper says about its own use of AI --------------------------------
#
# Tiers:  "sub"  the paper claims AI was used for the mathematics (ideas, proofs, computations,
#                checking arguments, formalization, code, examples, ...)
#         "wri"  the paper claims AI was used only for writing/editing/literature search
#         "men"  AI is mentioned (cited, discussed, studied) but no use of it is claimed

MODEL_TERM = re.compile(
    r"\b(?:Chat[- ]?GPT|GPT[- ]?\d[\w.]*|OpenAI|Codex|Claude(?!\s+(?!Opus|Sonnet|Haiku|Code|Fable|Instant|AI\b)[A-Z][a-z])|Anthropic|Opus|Sonnet|Haiku|Fable|Astra|Gemini|"
    r"DeepMind|Alpha(?:Proof|Evolve|Geometry)|FunSearch|Deep ?Think|DeepSeek|Qwen|Grok|Kimi|Mistral|LLaMA|Llama|"
    r"Copilot|Aristotle|LLMs?|large language models?|language models?|AI|A\.I\.|artificial intelligence|"
    r"chat ?bots?|AI[- ](?:tools?|systems?|models?|assistants?|agents?))\b"
)
DISCLOSURE_HEAD = re.compile(
    r"\b(?:(?:statement|declaration|disclosure|note|use|usage|acknowledg\w*)s?\s+(?:on|of|regarding|about|"
    r"concerning|for)\s+(?:the\s+)?(?:use\s+of\s+)?(?:generative\s+)?(?:AI|artificial intelligence|LLMs?|"
    r"large language models?|AI tools)|(?:generative\s+)?AI[- ](?:use|usage|disclosure|statement|declaration|"
    r"assistance)|useofai)\b",
    re.I,
)
USE_VERB = re.compile(
    r"\b(?:us(?:e|ed|es|ing)|employ\w*|utili[sz]\w*|consult\w*|assist\w*|help\w*|aid(?:ed)?|suggest\w*|"
    r"propos\w*|generat\w*|produc\w*|found|find|discover\w*|develop\w*|draft\w*|wr(?:ote|itten|iting)|"
    r"contribut\w*|deriv\w*|obtain\w*|carried out|perform\w*|check\w*|verif\w*|review\w*|prepar\w*|"
    r"benefit\w*|thank\w*|construct\w*|complet\w*|formali[sz]\w*|polish\w*|edit\w*|design\w*|"
    r"revis\w*|improv\w*|locat\w*|search\w*|inspir\w*|optimi[sz]\w*|flagged|corrected|explor\w*|based|"
    r"conversations?|discussions?|collaborat\w*)\b",
    re.I,
)
_M = MODEL_TERM.pattern
# A sentence that claims the authors used AI (rather than discussing or citing it).
CLAIM = re.compile(
    r"\b(?:we|I|the authors?|the writers?|our|us|me)\b(?:[^.]|\.\d){0,80}?\b(?:used|use|using|employed|"
    r"utili[sz]ed|consulted|relied|asked|prompted|queried|fed|submitted|benefit\w*|profit\w*|thank\w*|"
    r"acknowledge\w*|obtained|worked|made use|took advantage|initiated|developed|followed)\b"
    r"|\b(?:was|were|has been|have been|had been|is|are)\s+(?:also\s+|then\s+|extensively\s+|substantially\s+|"
    r"partially\s+|largely\s+|mainly\s+|solely\s+|only\s+)?(?:used|employed|utili[sz]ed|consulted|obtained|"
    r"generated|produced|found|proposed|suggested|derived|written|drafted|checked|verified|formali[sz]ed|"
    r"developed|designed|inspired|assisted|helped|prepared|discovered|constructed|proved|completed)\b"
    r"|\b(?:used|employed|utili[sz]ed|consulted|queried|prompted|asked)\s+(?:\w+\s+){0,4}?" + _M +
    r"|\b(?:conversations?|discussions?|collaborat\w*|interactions?|dialogues?|sessions?|partnership)\s+"
    r"(?:with|between)\s+(?:[^.]|\.\d){0,60}?" + _M +
    r"|\bwith\s+(?:the\s+)?(?:help|assistance|aid|support)\s+of\b|\bassisted\s+by\b|\bAI[- ]assisted\b"
    r"|\b(?:suggested|proposed|found|discovered|generated|written|drafted|produced|inspired|provided|"
    r"designed|developed)\s+(?:\w+\s+){0,3}?(?:by|with|through|via|from)\b"
    r"|" + _M + r"(?:[^.]|\.\d){0,40}?\b(?:assisted|helped|suggested|proposed|found|generated|produced|wrote|drafted|"
    r"derived|proved|checked|verified|provided|contributed|identified|flagged|corrected|pointed|improved|"
    r"optimi[sz]ed|examined|reviewed|came|devised|constructed|completed|solved)\b",
    re.I,
)
FUNDING = re.compile(r"\bgrants?\b|\bfund(?:ed|ing)\b|\bEPSRC\b|\bANR\b|\bERC\b|\bNSF\b|\bDFG\b|\bfellowship\b|"
                     r"\bsupport(?:ed)? (?:by|from|of) the\b", re.I)
PRONOUN = re.compile(r"\b(?:it|they|these|this tool|the (?:model|tool|system|assistant|agent)s?)\b", re.I)
NEGATION = re.compile(r"\b(?:not|no|never|without|nor|none)\b|n't\b", re.I)
# Uses that are about checking the writing rather than the mathematics.
WRITING_CHECKS = re.compile(
    r"\b(?:(?:consistency\s+)?check\w*|verif\w*|review\w*|correct\w*)\s+(?:of\s+|for\s+)?(?:the\s+)?"
    r"(?:typo\w*|grammar\w*|spelling|language|English|style|references|citations|bibliograph\w*|notation|"
    r"terminology|consistency|formatting|LaTeX|presentation|exposition)\b(?:\s+and\s+\w+)?",
    re.I,
)
# Mentions of research/writing in disclosure headings ("AI-assisted technologies in the research and writing
# process") are boilerplate, not claims.
BOILERPLATE = re.compile(r"\b(?:declaration|statement|disclosure)[^.]{0,120}?\bprocess\b|"
                         r"\bAI[- ]assisted technologies\b", re.I)
SUBSTANTIVE = re.compile(
    r"\b(?:proofs?|prov(?:e|ed|en|ing)|arguments?|lemmas?|theorems?|propositions?|corollar\w+|ideas?|"
    r"strateg\w+|construct\w*|deriv\w*|calculat\w*|comput\w*|estimates?|verif\w*|check\w*|"
    r"formali[sz]\w*|Lean|codes?|coding|programs?|scripts?|numeric\w*|simulat\w*|experiments?|examples?|"
    r"counterexamples?|conjectur\w*|bounds?|inequalit\w+|identit\w+|solv\w*|solutions?|results?|"
    r"insights?|steps?|analys[ie]s|algorithms?|techniques?|approach\w*|design\w*|substitutions?|"
    r"mathematical (?!exposition|writing|text|presentation|typesetting|English|language|style)\w+|"
    r"(?:the|this|our) research\b|"
    r"complet(?:ed|e) (?:this|the) (?:paper|work|project|manuscript)|(?:every|all) (?:phases?|stages?|parts?)|"
    r"used substantially|substantial(?:ly)? (?:use|assistance|contributions?)|collaborat\w*|co-?author\w*|"
    r"mathematically|carried out (?:in|with))\b",
    re.I,
)
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z\\(\[])|\s*¶[\s¶]*")


def classify_use(text: str) -> tuple[str, str]:
    """Return (tier, statement). statement quotes the sentences claiming use (empty for "men")."""
    use_sents: list[str] = []
    in_block = 0          # sentences remaining after an AI-use heading
    prev_accepted = False
    for sent in SENTENCE_SPLIT.split(text):
        sent = sent.strip()
        if not sent:
            continue
        if len(sent) > 1200:  # TeX debris without sentence breaks
            in_block, prev_accepted = max(0, in_block - 1), False
            continue
        head = DISCLOSURE_HEAD.search(sent)
        if head:
            in_block = 5
        has_model = MODEL_TERM.search(sent)
        accepted = False
        if USE_VERB.search(sent) and not NEGATION.search(sent) and not FUNDING.search(sent) \
                and not re.search(r"\bet al\b|\barXiv:\d|\bProceedings\b|\bpreprint\b", sent) \
                and not (not in_block and "\\cite" in sent):  # discussing cited work, not claiming use
            if has_model and (in_block or CLAIM.search(sent)):
                accepted = True
            elif prev_accepted and PRONOUN.search(sent[:25]):  # "It suggested ..." right after a claim
                accepted = True
        if accepted:
            if len(sent) > 450:
                anchor = (has_model or USE_VERB.search(sent)).start()
                lo = max(0, anchor - 150)
                sent = ("…" if lo else "") + sent[lo:anchor + 300] + "…"
            use_sents.append(sent)
        prev_accepted = accepted
        if in_block and not head:
            in_block -= 1
    if not use_sents:
        return "men", ""
    tier = "wri"
    for sent in use_sents:
        core = WRITING_CHECKS.sub(" ", BOILERPLATE.sub(" ", sent))
        if SUBSTANTIVE.search(core):
            tier = "sub"
            break
    statement = clean_snippet(" ".join(dict.fromkeys(use_sents)))
    if len(statement) > 900:
        statement = statement[:900].rsplit(" ", 1)[0] + "…"
    return tier, statement


TEXT_EXTS = (".tex", ".ltx", ".latex", ".bbl", ".txt")  # .bbl catches cited AI reports
MATH_RE = re.compile(r"\$\$.*?\$\$|\$[^$]{0,400}?\$|\\\[.*?\\\]|\\\(.*?\\\)", re.S)


def strip_tex(text: str) -> str:
    """Remove TeX comments and math, collapse whitespace. Keeps prose and commands."""
    out = []
    for line in text.splitlines():
        # Drop everything after an unescaped %.
        m = re.search(r"(?<!\\)%", line)
        out.append(line[: m.start()] if m else line)
    text = "\n".join(out)
    # Remove environments that are never prose.
    text = re.sub(r"\\begin\{(equation|align|gather|multline|eqnarray|tikzpicture|verbatim)\*?\}.*?"
                  r"\\end\{\1\*?\}", " ", text, flags=re.S)
    text = MATH_RE.sub(" ", text)
    text = re.sub(r"\n[ \t]*\n|\\\\|\\newline\b|(?<!\\)&|\\(?:sub)*section\*?|\\(?:sub)?paragraph\*?|\\item\b|\\caption\b",
                  " \u00b6 ", text)
    return re.sub(r"\s+", " ", text)


def clean_snippet(s: str) -> str:
    s = re.sub(r"\\(?:begin|end)\{[^}]*\}(?:\[[^\]]*\])?|\\label\{[^}]*\}", " ", s)
    s = re.sub(r"\\(?:c|C|auto|eq|page)?ref\*?\{[^}]*\}", "[ref]", s)
    s = re.sub(r"\\cite[a-zA-Z]*\*?(?:\[[^\]]*\])*\{[^}]*\}", "[cite]", s)
    s = re.sub(r"\\(?:emph|textit|textbf|texttt|textsc|url|href|cite[pt]?|ref|eqref)\*?(?:\[[^\]]*\])?", "", s)
    s = re.sub(r"\\[a-zA-Z]+\*?", " ", s)
    s = s.replace("\u00b6", " ").replace("{", "").replace("}", "").replace("~", " ").replace("``", "\u201c").replace("''", "\u201d")
    return re.sub(r"\s+", " ", s).strip()


def detect(text: str) -> dict:
    """Return {"f": [families], "s": [{"f": family, "t": term, "x": snippet}, ...]}."""
    text = VENUES.sub(" ", text)
    found: dict[str, tuple[str, str]] = {}
    for family, pat, needs_ctx in PATTERNS:
        if family in found:
            continue
        for m in pat.finditer(text):
            if needs_ctx:
                lo, hi = max(0, m.start() - CONTEXT_CHARS), m.end() + CONTEXT_CHARS
                window = text[lo:m.start()] + " " + text[m.end():hi]
                if not AI_CONTEXT.search(window):
                    continue
            lo, hi = max(0, m.start() - 140), m.end() + 140
            snippet = clean_snippet(text[lo:hi])
            found[family] = (m.group(0), ("\u2026" if lo > 0 else "") + snippet + "\u2026")
            break
    fams = [f for f in FAMILIES if f in found]
    out = {"f": fams, "s": [{"f": f, "t": found[f][0], "x": found[f][1]} for f in fams]}
    if fams:
        tier, statement = classify_use(text)
        out["tier"] = tier
        if statement:
            out["st"] = statement
            # Which models the use statement itself names (empty = unspecified).
            out["uf"] = [f for f in FAMILIES[:-1]
                         if any(fam == f and pat.search(statement) for fam, pat, _ in PATTERNS)]
    return out


# --------------------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------------------

_last_request = 0.0


def http_get(url: str, max_bytes: int | None = None, tries: int = 5) -> tuple[int, str, bytes]:
    global _last_request
    for attempt in range(tries):
        wait = REQUEST_GAP - (time.time() - _last_request)
        if wait > 0:
            time.sleep(wait)
        _last_request = time.time()
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = resp.read(max_bytes + 1 if max_bytes else -1)
                return resp.status, resp.headers.get("Content-Type", ""), data
        except urllib.error.HTTPError as e:
            if e.code in (404, 410, 403):
                return e.code, "", b""
            retry_after = e.headers.get("Retry-After") if e.headers else None
            delay = int(retry_after) if retry_after and retry_after.isdigit() else 30 * (attempt + 1)
            print(f"  HTTP {e.code} for {url}; retrying in {delay}s", file=sys.stderr)
            time.sleep(delay)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            print(f"  {e!r} for {url}; retrying", file=sys.stderr)
            time.sleep(30 * (attempt + 1))
    raise RuntimeError(f"giving up on {url}")


# --------------------------------------------------------------------------------------
# State
# --------------------------------------------------------------------------------------


def load_state() -> dict:
    if os.path.exists(STATE_PATH):
        with open(STATE_PATH) as f:
            return json.load(f)
    return {"harvested_through": None, "papers": {}}


def save_state(state: dict) -> None:
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=0, sort_keys=True, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, STATE_PATH)


# --------------------------------------------------------------------------------------
# harvest
# --------------------------------------------------------------------------------------


def harvest(state: dict, since: str | None, until: str | None) -> None:
    today = dt.datetime.now(dt.timezone.utc).date()
    if since is None:
        prev = state.get("harvested_through")
        # Re-read a few days back: OAI datestamps can lag announcement slightly.
        since = (dt.date.fromisoformat(prev) - dt.timedelta(days=3)).isoformat() if prev else START_DATE
    until = until or today.isoformat()
    papers = state["papers"]
    added = updated = 0
    for area in AREAS:
        oai_set = f"{area.split('.')[0]}:{area.replace('.', ':', 1) if '.' in area else area}"
        params = {"verb": "ListRecords", "metadataPrefix": "arXivRaw", "set": oai_set,
                  "from": since, "until": until}
        url = OAI_URL + "?" + urllib.parse.urlencode(params)
        page = 0
        while url:
            page += 1
            status, _, body = http_get(url)
            if status != 200:
                raise RuntimeError(f"OAI-PMH returned {status}")
            root = ET.fromstring(body)
            err = root.find("o:error", NS)
            if err is not None:
                if err.get("code") == "noRecordsMatch":
                    break
                raise RuntimeError(f"OAI-PMH error: {err.get('code')} {err.text}")
            n = 0
            for rec in root.iterfind(".//o:record", NS):
                if rec.find("o:header", NS).get("status") == "deleted":
                    continue
                m = rec.find(".//r:arXivRaw", NS)
                if m is None:
                    continue
                n += 1
                pid = m.findtext("r:id", namespaces=NS)
                versions = m.findall("r:version", NS)
                v1 = parsedate_to_datetime(versions[0].findtext("r:date", namespaces=NS))
                v1_day = v1.astimezone(dt.timezone.utc).date().isoformat()
                if v1_day < START_DATE:
                    continue
                cats = m.findtext("r:categories", namespaces=NS).split()
                title = re.sub(r"\s+", " ", m.findtext("r:title", namespaces=NS) or "").strip()
                comments = m.findtext("r:comments", namespaces=NS) or ""
                withdrawn = bool(re.search(r"\bwithdrawn\b", comments, re.I)) and \
                    (versions[-1].findtext("r:size", namespaces=NS) or "").strip() in ("", "0kb", "1kb")
                p = papers.get(pid)
                if p is None:
                    papers[pid] = {"d": v1_day, "c": cats, "t": title, "v": len(versions)}
                    if withdrawn:
                        papers[pid]["scan"] = "withdrawn"
                    added += 1
                else:
                    p.update({"d": v1_day, "c": cats, "t": title, "v": len(versions)})
                    updated += 1
            token = root.find(".//o:resumptionToken", NS)
            total = token.get("completeListSize") if token is not None else None
            print(f"  {area} page {page}: {n} records" + (f" (of {total})" if total else ""), file=sys.stderr)
            if token is not None and (token.text or "").strip():
                url = OAI_URL + "?" + urllib.parse.urlencode(
                    {"verb": "ListRecords", "resumptionToken": token.text.strip()})
            else:
                url = None
    state["harvested_through"] = until
    print(f"harvest {since}..{until}: {added} new, {updated} updated, {len(papers)} total", file=sys.stderr)


# --------------------------------------------------------------------------------------
# scan
# --------------------------------------------------------------------------------------


def pdf_to_text(data: bytes) -> str | None:
    exe = shutil.which("pdftotext")
    if not exe:
        return None
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "paper.pdf")
        with open(path, "wb") as f:
            f.write(data)
        try:
            r = subprocess.run([exe, "-q", "-enc", "UTF-8", path, "-"], capture_output=True, timeout=180)
        except subprocess.TimeoutExpired:
            return ""
        return r.stdout.decode("utf-8", "replace")


def source_to_text(data: bytes) -> tuple[str, str]:
    """Return (kind, text). kind is 'tex', 'pdf', 'pdf_pending' or 'empty'."""
    if data[:2] == b"\x1f\x8b":
        try:
            data = gzip.decompress(data)
        except (OSError, EOFError):
            pass
    if data[:5] == b"%PDF-":
        text = pdf_to_text(data)
        return ("pdf_pending", "") if text is None else ("pdf", text)
    chunks: list[str] = []
    try:
        with tarfile.open(fileobj=io.BytesIO(data)) as tf:
            for member in tf.getmembers():  # read in memory only; nothing is written to disk
                if not member.isfile() or member.size > 20 * 1024 * 1024:
                    continue
                if not member.name.lower().endswith(TEXT_EXTS):
                    continue
                fobj = tf.extractfile(member)
                if fobj:
                    chunks.append(fobj.read().decode("utf-8", "replace"))
        if not chunks:
            return "empty", ""
        return "tex", "\n".join(chunks)
    except tarfile.TarError:
        # A single gzipped TeX file.
        return "tex", data.decode("utf-8", "replace")


def cache_path(pid: str) -> str | None:
    d = os.environ.get("ARXIV_TRACKER_CACHE")
    return os.path.join(d, pid.replace("/", "_") + ".txt.gz") if d else None


def cache_put(pid: str, text: str) -> None:
    path = cache_path(pid)
    if path:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with gzip.open(path, "wt", encoding="utf-8") as f:
            f.write(text)


def prepare_text(kind: str, raw: str) -> str:
    if kind == "tex":
        return strip_tex(raw)
    return re.sub(r"\s+", " ", re.sub(r"\n[ \t]*\n", " \u00b6 ", raw))  # pdftotext output


def apply_detect(p: dict, text: str) -> None:
    hit = detect(text)
    if hit["f"]:
        p["ai"] = hit
    else:
        p.pop("ai", None)


def redetect(state: dict) -> None:
    """Re-run detection on cached texts (set ARXIV_TRACKER_CACHE) after changing the patterns."""
    n = 0
    for pid, p in state["papers"].items():
        path = cache_path(pid)
        if p.get("scan") in ("tex", "pdf") and path and os.path.exists(path):
            with gzip.open(path, "rt", encoding="utf-8") as f:
                apply_detect(p, prepare_text(p["scan"], f.read()))
            n += 1
    print(f"redetect: {n} papers re-checked", file=sys.stderr)


def scan(state: dict, max_minutes: float, limit: int | None, rescan_pdf: bool) -> None:
    papers = state["papers"]
    todo = [pid for pid, p in papers.items()
            if "scan" not in p or (rescan_pdf and p.get("scan") == "pdf_pending")]
    todo.sort(key=lambda pid: (papers[pid]["d"], pid), reverse=True)  # newest first
    if limit:
        todo = todo[:limit]
    deadline = time.time() + max_minutes * 60
    print(f"scan: {len(todo)} papers to scan", file=sys.stderr)
    done = 0
    for pid in todo:
        if time.time() > deadline:
            print("scan: time budget reached", file=sys.stderr)
            break
        p = papers[pid]
        status, ctype, data = http_get(SRC_URL.format(id=pid), max_bytes=MAX_SOURCE_BYTES)
        if status != 200 or not data:
            p["scan"] = "nosrc"
        elif len(data) > MAX_SOURCE_BYTES:
            p["scan"] = "toobig"
        else:
            kind, raw = source_to_text(data)
            p["scan"] = kind
            if kind in ("tex", "pdf"):
                raw = raw[:MAX_TEXT_CHARS]
                cache_put(pid, raw)
                apply_detect(p, prepare_text(kind, raw))
        p["sv"] = p.get("v", 1)  # version that was scanned
        done += 1
        if done % 25 == 0:
            save_state(state)
            n_ai = sum(1 for q in papers.values() if q.get("ai"))
            print(f"  scanned {done}/{len(todo)} (latest {p['d']}); {n_ai} AI-mentioning so far", file=sys.stderr)
    save_state(state)
    print(f"scan: scanned {done} papers", file=sys.stderr)


# --------------------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------------------


TIERS = {"pending": 0, "none": 1, "men": 2, "wri": 3, "sub": 4, "unscannable": 5}


def paper_tier(p: dict) -> int:
    scan_status = p.get("scan")
    if scan_status is None or scan_status == "pdf_pending":
        return TIERS["pending"]
    if scan_status not in ("tex", "pdf"):
        return TIERS["unscannable"]
    ai = p.get("ai")
    if not ai:
        return TIERS["none"]
    return TIERS[ai.get("tier", "men")]


def build(state: dict) -> None:
    """Compact output for the page; categories are indexed to keep the file small."""
    papers = state["papers"]
    cats: list[str] = []
    cat_index: dict[str, int] = {}

    def ci(c: str) -> int:
        if c not in cat_index:
            cat_index[c] = len(cats)
            cats.append(c)
        return cat_index[c]

    for a in AREAS:
        ci(a)
    rows = []
    details = {}
    model_fams = FAMILIES[:-1]  # openai, anthropic, google, other
    for pid in sorted(papers, key=lambda k: (papers[k]["d"], k)):
        p = papers[pid]
        tier = paper_tier(p)
        models = 0
        if tier >= TIERS["men"] and tier != TIERS["unscannable"]:
            ai = p["ai"]
            for f in ai.get("uf", []):
                models |= 1 << model_fams.index(f)
            quote = ai.get("st") or (ai["s"][0]["x"] if ai.get("s") else "")
            if len(quote) > 700:
                quote = quote[:700].rsplit(" ", 1)[0] + "\u2026"
            details[pid] = {"t": p["t"], "q": quote}
        rows.append([pid, p["d"], [ci(c) for c in p["c"]], tier, models])
    out = {
        "generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "areas": AREAS,
        "start": START_DATE,
        "models": model_fams,
        "cats": cats,
        # [arXiv id, v1 submission date (UTC), category indices (first = primary), tier, model bitmask]
        # tier: 0 not yet scanned, 1 no AI mention, 2 mention only, 3 other use (writing/unspecified),
        #       4 substantive use, 5 source could not be scanned
        "papers": rows,
        "details": details,  # title and quoted AI statement for tiers 2-4
    }
    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w") as f:
        json.dump(out, f, separators=(",", ":"), ensure_ascii=False)
    from collections import Counter
    counts = Counter(r[3] for r in rows)
    names = {v: k for k, v in TIERS.items()}
    print("build: " + ", ".join(f"{names[k]}={counts[k]}" for k in sorted(counts)) + f" -> {OUT_PATH}",
          file=sys.stderr)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("steps", nargs="+", choices=["harvest", "scan", "redetect", "build"])
    ap.add_argument("--since", help="harvest from this date (default: a few days before last harvest)")
    ap.add_argument("--until", help="harvest until this date (default: today)")
    ap.add_argument("--max-minutes", type=float, default=300, help="time budget for scanning")
    ap.add_argument("--limit", type=int, help="scan at most this many papers")
    ap.add_argument("--rescan-pdf", action="store_true", help="retry PDF-only papers (needs pdftotext)")
    args = ap.parse_args()
    state = load_state()
    for step in args.steps:
        if step == "harvest":
            harvest(state, args.since, args.until)
            save_state(state)
        elif step == "scan":
            scan(state, args.max_minutes, args.limit, args.rescan_pdf)
        elif step == "redetect":
            redetect(state)
            save_state(state)
        elif step == "build":
            build(state)


if __name__ == "__main__":
    main()
