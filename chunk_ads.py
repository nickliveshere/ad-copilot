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
EASA_AD = re.compile(r"EASA AD (\d{4}-\d{4}(?:R\d+)?)")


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
            "ad_number": ad_number,
            "status": info.get("status", "unknown"),
            "superseded_by": info.get("superseded_by") or "",
            "effective_date": info.get("effective_date") or "",
            "source_url": info.get("source_url") or "",
            "subject": info.get("subject") or "",
            "models": ", ".join(info.get("models") or []),
            "easa_ads": ", ".join(easa_ads),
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

    with CHUNKS_FILE.open("w", encoding="utf-8") as f:
        for chunk in chunks:
            f.write(json.dumps(chunk, ensure_ascii=False) + "\n")

    print(f"Split {len(index)} ADs into {len(chunks)} paragraphs.")
    print(f"Saved to {CHUNKS_FILE}")
    for problem in problems:
        print("  Warning:", problem)


# Only run main() when this file is run directly (not when imported).
if __name__ == "__main__":
    main()
