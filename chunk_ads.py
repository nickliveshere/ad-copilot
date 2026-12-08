"""Split every AD in our library into its lettered paragraphs.

Why we do this:
    Every FAA AD has the same skeleton of lettered paragraphs:
        (a) Effective Date      (e) Unsafe Condition
        (b) Affected ADs        (f) Compliance
        (c) Applicability       (g) Required Actions / Requirements
        (d) Subject             (h), (i), ... exceptions, extra provisions
    A planner never quotes "the whole AD". They say "AD 2026-17-01,
    paragraph (g)". So we cut each AD into those paragraphs ("chunks").
    Later the copilot searches the chunks and quotes the exact one it
    used, which is the citation.

    Very long paragraphs are cut again at their numbered sub-paragraphs,
    for example (h)(1), (h)(2), because the search model only reads the
    first few hundred words of each chunk.

    Stage 5 adds the EASA ADs that the FAA ADs adopt (downloaded by
    fetch_easa.py). An EASA AD is laid out differently: named sections
    (Applicability, Reason, Required Action(s) and Compliance Time(s),
    Ref. Publications, Remarks) and numbered work steps (1), (2), (3).
    Each numbered step becomes its own chunk, cited as
    "EASA AD 2026-0142, paragraph (2)".

What this script produces:
    data/chunks.jsonl   one line per chunk: its text plus "metadata"
                        (AD number, paragraph, status, source link...)

Run it with:
    python chunk_ads.py
"""

# ---------------------------------------------------------------------
# 1. Tools we need
# ---------------------------------------------------------------------
import json                     # reads and writes JSON data
import re                       # "regular expressions": text patterns
from pathlib import Path        # handles folder and file paths

# ---------------------------------------------------------------------
# 2. Settings
# ---------------------------------------------------------------------
DATA_DIR = Path("data")
AD_DIR = DATA_DIR / "ads"
INDEX_FILE = DATA_DIR / "ad_index.json"
CHUNKS_FILE = DATA_DIR / "chunks.jsonl"
EASA_DIR = DATA_DIR / "easa"
EASA_INDEX = DATA_DIR / "easa_index.json"

# A paragraph longer than this (in characters, about 300 words) is cut
# at its numbered sub-paragraphs (1), (2), (3)...
MAX_CHARS = 2000

# ---------------------------------------------------------------------
# 3. Text patterns (regular expressions)
# ---------------------------------------------------------------------
# A paragraph heading is a line that starts at the very left edge with
# a letter in brackets, a space, and a capital letter, e.g.
#     (e) Unsafe Condition
# ^ means "start of a line", ([a-z]) captures the letter, (.+) the title.
HEADING = re.compile(r"^\(([a-z])\) ([A-Z].*)$", re.MULTILINE)

# A numbered sub-paragraph is indented by 4 spaces, e.g. "    (2) Where..."
SUB_PARAGRAPH = re.compile(r"^    \((\d+)\) ", re.MULTILINE)

# The AD's own text ends where the FAA official signs it.
SIGNATURE = re.compile(r"^\s*Issued (on|in) ", re.MULTILINE)

# EASA AD numbers look like "EASA AD 2025-0193" or "EASA AD 2022-0111R1".
# \s+ also matches a line break between "EASA AD" and the number.
EASA_AD = re.compile(r"EASA AD\s+(\d{4}-\d{4}(?:R\d+)?)")

# The named sections of an EASA AD, each at the start of a line and
# followed by a colon, e.g. "Reason:".
EASA_SECTIONS = {
    "Applicability": "applicability",
    "Definitions": "definitions",
    "Reason": "reason",
    "Required Action(s) and Compliance Time(s)": "required actions",
    "Ref. Publications": "ref. publications",
    "Remarks": "remarks",
}
# PDF text sometimes breaks a heading over two lines, so any space in a
# heading may also be a line break (\s+).
EASA_SECTION = re.compile(
    r"^(" + "|".join(re.escape(name).replace(r"\ ", r"\s+")
                     for name in EASA_SECTIONS) + r")\s*:",
    re.MULTILINE)

# A numbered work step starts a line: "(1) Inspection: Before ..."
EASA_STEP = re.compile(r"^\((\d+)\)\s*", re.MULTILINE)


# ---------------------------------------------------------------------
# 4. Helper functions
# ---------------------------------------------------------------------
def tidy(text):
    """Join the Federal Register's short wrapped lines into normal text.

    The official .txt file breaks lines at about 70 characters. We keep
    paragraph breaks but squeeze runs of spaces and line breaks.
    """
    text = re.sub(r"[ \t]+", " ", text)         # many spaces -> one
    text = re.sub(r"\n{3,}", "\n\n", text)      # many blank lines -> one
    return text.strip()


def get_summary(full_text):
    """Return the plain-English SUMMARY the FAA writes above the AD."""
    match = re.search(r"SUMMARY:(.*?)(?:DATES:|ADDRESSES:)", full_text, re.DOTALL)
    return tidy(match.group(1)) if match else ""


def get_ad_body(full_text):
    """Return only the legally binding part: from (a) to the signature.

    Everything above (a) is the FAA's background discussion and public
    comments. Useful reading, but not the rule a mechanic must follow.
    """
    first = HEADING.search(full_text)
    if not first:
        return ""
    body = full_text[first.start():]
    end = SIGNATURE.search(body)
    if end:
        body = body[:end.start()]
    return body


def split_paragraphs(body):
    """Cut the AD body into (letter, title, text) paragraphs."""
    headings = list(HEADING.finditer(body))
    paragraphs = []
    for i, heading in enumerate(headings):
        # Each paragraph runs until the next heading (or the end).
        start = heading.end()
        end = headings[i + 1].start() if i + 1 < len(headings) else len(body)
        letter = heading.group(1)
        title = heading.group(2).strip()
        paragraphs.append((letter, title, body[start:end]))
    return paragraphs


def split_long_paragraph(letter, text):
    """Cut a long paragraph at (1), (2)... and label each piece.

    Returns a list of (label, text), e.g. [("(h)", intro), ("(h)(1)", ...)].
    Short paragraphs come back as a single piece.
    """
    label = f"({letter})"
    subs = list(SUB_PARAGRAPH.finditer(text))
    if len(text) <= MAX_CHARS or not subs:
        return [(label, text)]

    pieces = []
    intro = text[:subs[0].start()]
    if intro.strip():
        pieces.append((label, intro))
    for i, sub in enumerate(subs):
        end = subs[i + 1].start() if i + 1 < len(subs) else len(text)
        pieces.append((f"{label}({sub.group(1)})", text[sub.start():end]))
    return pieces


def split_easa_steps(text):
    """Cut the Required Actions section at its numbered steps.

    Returns a list of (label, sub-heading, text). The numbers must go up
    one at a time, (1), (2), (3)..., so a line that happens to start
    with "(2)" in the middle of a sentence is not mistaken for a step.
    EASA puts short sub-headings such as "Inspection:" or "Corrective
    Action(s):" above groups of steps; we keep them as the heading.
    """
    starts = []
    for match in EASA_STEP.finditer(text):
        if int(match.group(1)) == len(starts) + 1:
            starts.append(match)
    if not starts:
        return [("required actions", "", text)]

    pieces = []
    intro = text[:starts[0].start()]
    if intro.strip():
        pieces.append(("required actions", "", intro))
    sub_heading = sub_heading_at_end(intro)
    for i, start in enumerate(starts):
        end = starts[i + 1].start() if i + 1 < len(starts) else len(text)
        piece = text[start.start():end]
        # A sub-heading at the end of this piece belongs to the next one.
        next_heading = sub_heading_at_end(piece)
        if next_heading:
            piece = piece.rstrip()[:-len(next_heading) - 1]
        pieces.append((f"({start.group(1)})", sub_heading, piece))
        sub_heading = next_heading or sub_heading
    return pieces


def sub_heading_at_end(text):
    """Return a short last line ending in ':' (e.g. "Inspection:")."""
    lines = [line.strip() for line in text.strip().splitlines()]
    if lines and lines[-1].endswith(":") and len(lines[-1]) <= 60:
        return lines[-1].rstrip(":")
    return ""


def easa_chunks(faa_index):
    """Turn each downloaded EASA AD into chunks (stage 5)."""
    if not EASA_INDEX.exists():
        return [], ["no data/easa_index.json yet: run fetch_easa.py "
                    "to add EASA work steps"]
    index = json.loads(EASA_INDEX.read_text(encoding="utf-8"))
    chunks, problems = [], []
    for number, info in sorted(index.items()):
        if info.get("status") == "cancelled":
            continue        # EASA withdrew it: nothing to do, no text
        txt = EASA_DIR / f"{number}.txt"
        if not txt.exists():
            problems.append(f"EASA AD {number}: text file missing")
            continue
        text = txt.read_text(encoding="utf-8")
        sections = list(EASA_SECTION.finditer(text))
        if not sections:
            problems.append(f"EASA AD {number}: no sections found")
            continue

        adopted_by = info.get("adopted_by_faa", [])
        # If EASA's site only gave us a later revision's text, cite that
        # revision, so the planner opens the document the words came from.
        text_from = info.get("text_from") or number
        subject = info.get("title", "")
        if not subject and adopted_by:
            subject = faa_index.get(adopted_by[0], {}).get("subject", "")
        shared = {
            "authority": "EASA",
            "ad_number": number,
            "status": info.get("status", "unknown"),
            "superseded_by": info.get("superseded_by", ""),
            "newer_revision": info.get("newer_revision", ""),
            "effective_date": info.get("effective_date", ""),
            "source_url": info.get("page_url", ""),
            "subject": subject,
            "models": info.get("models", ""),
            "easa_ads": "",
            "adopted_by": ", ".join(adopted_by),
            "text_from": text_from,
        }

        # The header block (AD number, dates, supersedure, ATA chapter)
        # before the first section, then each named section.
        pieces = [("header", "Header", text[:sections[0].start()])]
        for i, section in enumerate(sections):
            end = (sections[i + 1].start() if i + 1 < len(sections)
                   else len(text))
            name = " ".join(section.group(1).split())   # undo line breaks
            body = text[section.end():end]
            if EASA_SECTIONS[name] == "required actions":
                steps = split_easa_steps(body)
                if len(steps) == 1:
                    problems.append(f"EASA AD {number}: no numbered "
                                    "steps found in Required Actions")
                for label, sub, piece in steps:
                    heading = f"{name}: {sub}" if sub else name
                    pieces.append((label, heading, piece))
            else:
                pieces.append((EASA_SECTIONS[name], name, body))

        seen = set()
        for label, heading, piece in pieces:
            piece = tidy(piece)
            if not piece:
                continue
            chunk_id = f"EASA_{number}_{label}"
            while chunk_id in seen:
                chunk_id += "+"
            seen.add(chunk_id)
            if label.startswith("("):
                citation = f"EASA AD {text_from}, paragraph {label}"
            else:
                citation = f"EASA AD {text_from}, {heading}"
            header = f"{citation}. Subject: {subject}"
            chunks.append({
                "id": chunk_id,
                "text": f"{header}\n{piece}",
                "metadata": {**shared, "paragraph": label,
                             "heading": heading, "citation": citation},
            })
    return chunks, problems


# ---------------------------------------------------------------------
# 5. Main program
# ---------------------------------------------------------------------
def main():
    index = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
    chunks = []
    problems = []

    for ad_number, info in sorted(index.items()):
        ad_file = AD_DIR / f"{ad_number}.txt"
        if not ad_file.exists():
            problems.append(f"{ad_number}: text file missing")
            continue
        full_text = ad_file.read_text(encoding="utf-8")
        body = get_ad_body(full_text)
        paragraphs = split_paragraphs(body)
        if not paragraphs:
            problems.append(f"{ad_number}: no lettered paragraphs found")
            continue

        # Which EASA ADs does this FAA AD mention? Many recent ones simply
        # say "do what EASA AD 2025-0193 says", so the real task list is
        # in the EASA AD (Airbus is European, so EASA is its main regulator).
        easa_ads = sorted(set(EASA_AD.findall(body)))

        # Information copied onto every chunk of this AD, so any search
        # hit can say how current it is and link the official source.
        shared = {
            "authority": "FAA",
            "ad_number": ad_number,
            "status": info.get("status", "unknown"),
            "superseded_by": info.get("superseded_by") or "",
            "effective_date": info.get("effective_date") or "",
            "source_url": info.get("source_url") or "",
            "subject": info.get("subject") or "",
            "models": ", ".join(info.get("models") or []),
            "easa_ads": ", ".join(easa_ads),
            "newer_revision": "",
            "adopted_by": "",
        }

        # One extra chunk with the FAA's plain-English summary. It is
        # the easiest text to match a question like "cargo door cracks".
        pieces = [("summary", "Summary", get_summary(full_text))]
        for letter, title, text in paragraphs:
            for label, piece in split_long_paragraph(letter, text):
                pieces.append((label, title, piece))

        seen = set()
        for label, title, text in pieces:
            text = tidy(text)
            if not text:
                continue
            # A few ADs reuse a letter by mistake; keep IDs unique.
            chunk_id = f"{ad_number}_{label}"
            while chunk_id in seen:
                chunk_id += "+"
            seen.add(chunk_id)

            citation = (f"AD {ad_number}, paragraph {label}"
                        if label != "summary" else f"AD {ad_number}, summary")
            # We put a short header in front of the text so the search
            # also "knows" which AD and topic each chunk belongs to.
            header = f"{citation} ({title}). Subject: {shared['subject']}"
            chunks.append({
                "id": chunk_id,
                "text": f"{header}\n{text}",
                "metadata": {**shared, "paragraph": label,
                             "heading": title, "citation": citation},
            })

    faa_count = len(chunks)
    extra, easa_problems = easa_chunks(index)
    chunks.extend(extra)
    problems.extend(easa_problems)

    with CHUNKS_FILE.open("w", encoding="utf-8") as f:
        for chunk in chunks:
            f.write(json.dumps(chunk, ensure_ascii=False) + "\n")

    print(f"Split {len(index)} FAA ADs into {faa_count} paragraphs.")
    easa_ads = {c["metadata"]["ad_number"] for c in extra}
    print(f"Split {len(easa_ads)} EASA ADs into {len(extra)} paragraphs.")
    print(f"Saved to {CHUNKS_FILE}")
    for problem in problems:
        print("  Warning:", problem)


# Only run main() when this file is run directly (not when imported).
if __name__ == "__main__":
    main()
