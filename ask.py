"""Ask the AD copilot a question and get a plain-English answer with citations.

This is the full "RAG" loop (Retrieval-Augmented Generation):
    1. Retrieve: search.py's search finds the AD paragraphs that best
       match the question (ChromaDB, on your own computer).
    2. Augment:  we paste those paragraphs into the message to Claude,
       with strict rules: answer ONLY from them and cite each one.
    3. Generate: Claude writes the answer, e.g.
       "Inspect the door frame for cracks (AD 2026-17-01, para (g))."

Stage 5: most recent FAA ADs for the A320 just say "comply with EASA AD
xxxx" in paragraph (g), with a list of exceptions in paragraph (h). So
for every FAA AD we find, we also give Claude its (g) and its
"Exceptions to EASA AD" paragraph, plus the numbered work steps of the
EASA AD it adopts. Claude then lists the real tasks, citing both.

Why the strict rules? In maintenance a claim without a source is
worthless: a planner must be able to open the AD and check it. So
Claude may only use the paragraphs we give it, must cite them, and must
say "I could not find this" instead of guessing.

Run it with:
    python ask.py
Then type a question at the "Question:" prompt, e.g.
    What do I have to do about cracks at the bulk cargo door?
Press Enter on an empty line to quit.
"""

import re

import anthropic
import chromadb
from dotenv import load_dotenv

from chunk_ads import EASA_AD     # the "EASA AD 2026-0142" text pattern

DB_DIR = "chroma_db"
COLLECTION = "ad_paragraphs"
MODEL = "claude-haiku-5-5"   # fast and cheap for testing; Sonnet later
RESULTS = 8                  # how many paragraphs Claude gets to read
MIN_MATCH = 0.30             # below this, a paragraph is "not about it"
KEYWORD_RESULTS = 3          # extra paragraphs per exact term (keyword boost)
KEYWORD_MIN_MATCH = 0.20     # keyword hits contain the exact term, so we
                             # accept a looser match in meaning
NEWER_AD_PARAGRAPHS = 3      # extra paragraphs pulled from a newer AD
ACTIONS_PARAGRAPH = "(g)"    # in FAA ADs, (g) holds the required actions
MAX_EASA_ADS = 3             # EASA ADs to open per question
MAX_EASA_STEPS = 8           # numbered EASA work steps per EASA AD

DISCLAIMER = ("Learning project only: NOT for real maintenance or "
              "airworthiness decisions. Always read the official AD.\n"
              "EASA AD text: source EASA (ad.easa.europa.eu), "
              "(c) European Union, reproduced with acknowledgement.")

# The "system prompt": standing rules Claude follows for every question.
SYSTEM_PROMPT = """You help aviation maintenance planners understand FAA \
Airworthiness Directives (ADs) for the Airbus A320 family, and the EASA \
ADs that the FAA ADs adopt.

Rules:
1. Answer ONLY from the AD paragraphs provided in the message. Do not use \
outside knowledge about aircraft, ADs or regulations.
2. After every fact, cite its source in brackets exactly like this: \
(AD 2026-17-01, para (g)). For a summary chunk write (AD 2026-17-01, summary). \
For an EASA paragraph write (EASA AD 2026-0142, para (2)), or the section \
name, e.g. (EASA AD 2026-0142, Applicability).
3. If a paragraph is marked SUPERSEDED, say clearly that the AD was \
replaced and by which AD, and that the newer AD is the one to follow.
4. Many FAA ADs contain no work steps themselves: paragraph (g) just says \
"comply with EASA AD xxxx". Then:
 a. Say so and cite the FAA paragraph (g).
 b. If paragraphs of that EASA AD are provided, list its work steps and \
compliance times from them, citing each EASA paragraph.
 c. Apply the FAA "Exceptions to EASA AD" paragraph if provided: for US \
aircraft it changes or removes parts of the EASA AD. Say which step it \
changes and cite it.
 d. If no EASA paragraphs are provided, say the work steps are in the EASA \
AD, which is not in the library.
7. If an EASA source is marked REVISED, the FAA AD still requires the \
revision it names, but say that EASA has issued a newer revision (give its \
number) that a planner should check. If marked SUPERSEDED, say by which \
EASA AD. If a source says "Text taken from", the FAA AD names an earlier \
revision whose text was not available: say the steps shown come from that \
later revision and may differ slightly.
5. If the paragraphs do not answer the question, say "I could not find \
this in the AD library" and stop. Never guess.
6. Write in plain English for a beginner: short sentences, explain \
jargon briefly. Keep it under about 350 words."""


def search(collection, question, n, where=None):
    """Return a list of (text, metadata, match score) for a question."""
    results = collection.query(query_texts=[question], n_results=n,
                               where=where)
    hits = []
    for text, meta, distance in zip(results["documents"][0],
                                    results["metadatas"][0],
                                    results["distances"][0]):
        hits.append((text, meta, 1 - distance))   # higher = better match
    return hits


# --- Keyword boost ("hybrid search") ------------------------------------
# Search by meaning alone can miss the one detail that matters. "Cracks in
# the wing rib 5" matched other wing-crack ADs, while the right AD talks
# about "damage" to the "main landing gear support rib 5" and never says
# "wing". A planner would spot "rib 5" at once. So we also pick out exact
# terms from the question and add the best paragraphs that CONTAIN them:
#   - a part name followed by a number: "rib 5", "frame 47", "zone 191"
#   - AD numbers: "2026-18-03" (FAA) or "2026-0142" (EASA)
#   - part numbers: a mix of letters and digits, e.g. "D5327047720000"
NAME_NUMBER = re.compile(r"\b([A-Za-z]{3,})\s+(\d{1,4}[A-Za-z]?)\b")
AD_NUMBER = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{4}-\d{4}(?:R\d+)?\b")
PART_NUMBER = re.compile(r"\b(?=[A-Z0-9-]*\d)(?=[A-Z0-9-]*[A-Z])[A-Z0-9-]{6,}\b")
NOT_A_PART_NAME = {"the", "and", "for", "with", "about", "than", "after",
                   "before", "within", "every", "per", "from", "since",
                   "model", "models", "airbus", "year", "years", "last",
                   "next", "first", "over", "under", "into", "have"}


def key_terms(question):
    """Return the exact terms in a question worth a keyword search."""
    terms = []
    for name, number in NAME_NUMBER.findall(question):
        if name.lower() not in NOT_A_PART_NAME:
            terms.append(f"{name.lower()} {number}")
    terms += AD_NUMBER.findall(question)
    terms += [t for t in PART_NUMBER.findall(question)
              if not re.fullmatch(r"A3[12]\d(-\w+)?", t)]   # not "A320"
    return list(dict.fromkeys(terms))      # drop repeats, keep the order


def keyword_search(collection, question, term):
    """Best paragraphs (by meaning) among those containing the term."""
    # ChromaDB's "$contains" is case-sensitive: try "rib 5" and "Rib 5".
    hits = []
    for variant in dict.fromkeys([term, term[:1].upper() + term[1:]]):
        results = collection.query(
            query_texts=[question], n_results=KEYWORD_RESULTS,
            where_document={"$contains": variant})
        for text, meta, distance in zip(results["documents"][0],
                                        results["metadatas"][0],
                                        results["distances"][0]):
            hits.append((text, meta, 1 - distance))
    hits.sort(key=lambda h: h[2], reverse=True)
    return [h for h in hits[:KEYWORD_RESULTS] if h[2] >= KEYWORD_MIN_MATCH]


def retrieve(collection, question):
    """Find the paragraphs worth showing Claude."""
    # Keyword boost first: an exact term like "rib 5" is the most specific
    # clue in a question, so its paragraphs go at the front of the list
    # (and their EASA work steps are opened first, below).
    hits, seen = [], set()
    for term in key_terms(question):
        for hit in keyword_search(collection, question, term):
            if hit[1]["citation"] not in seen:
                hits.append(hit)
                seen.add(hit[1]["citation"])
    # Then the usual search by meaning.
    for hit in search(collection, question, RESULTS):
        if hit[2] >= MIN_MATCH and hit[1]["citation"] not in seen:
            hits.append(hit)
            seen.add(hit[1]["citation"])

    # If a matching AD has been superseded, also fetch the best matching
    # paragraphs of the newer AD: in real life that is the one to follow.
    have = {meta["citation"] for _, meta, _ in hits}
    newer_ads = {meta["superseded_by"] for _, meta, _ in hits
                 if meta["status"] == "superseded" and meta["superseded_by"]}
    for ad in sorted(newer_ads):
        try:
            extra = search(collection, question, NEWER_AD_PARAGRAPHS,
                           where={"ad_number": ad})
        except Exception:
            extra = []     # newer AD not in our library (e.g. other models)
        for hit in extra:
            if hit[1]["citation"] not in have:
                hits.append(hit)
                have.add(hit[1]["citation"])

    def add(text, meta):
        if meta["citation"] not in have:
            hits.append((text, meta, 0.0))
            have.add(meta["citation"])

    # Which FAA ADs did we find? A direct hit on an EASA paragraph counts
    # for the FAA AD(s) that adopt it.
    faa_ads = []
    for _, meta, _ in hits:
        if meta.get("authority") == "EASA":
            candidates = meta.get("adopted_by", "").split(", ")
        else:
            candidates = [meta["ad_number"]]
        for ad in candidates:
            if ad and ad not in faa_ads:
                faa_ads.append(ad)

    # A question like "what do I have to do?" often matches the AD's
    # description of the problem, not its list of actions. So for every
    # FAA AD we found, always add paragraph (g), "Required Actions", and
    # any "Exceptions to EASA AD" paragraph, and note which EASA ADs (g)
    # tells us to follow.
    easa_ads = []
    for ad in faa_ads:
        found = collection.get(where={"ad_number": ad})
        for text, meta in zip(found["documents"], found["metadatas"]):
            if meta.get("authority") == "EASA":
                continue
            is_actions = meta["paragraph"].startswith(ACTIONS_PARAGRAPH)
            is_exceptions = "exception" in meta["heading"].lower()
            if is_actions or is_exceptions:
                add(text, meta)
            if is_actions:
                for number in EASA_AD.findall(text):
                    if number not in easa_ads:
                        easa_ads.append(number)

    # Open those EASA ADs and add their numbered work steps.
    for number in easa_ads[:MAX_EASA_ADS]:
        for text, meta in easa_steps(collection, question, number):
            add(text, meta)
    return hits


def easa_steps(collection, question, number):
    """Return the numbered work steps (1), (2)... of one EASA AD.

    Short ADs: all steps, in order. Long ADs: the steps that best match
    the question, so Claude's reading list stays a sensible size.
    """
    where = {"$and": [{"ad_number": number}, {"authority": "EASA"}]}
    found = collection.get(where=where)
    steps = [(text, meta) for text, meta
             in zip(found["documents"], found["metadatas"])
             if meta["paragraph"].startswith("(")]
    if not steps:
        # A few EASA ADs don't number their steps; then give Claude the
        # whole "Required Action(s)" section instead.
        steps = [(text, meta) for text, meta
                 in zip(found["documents"], found["metadatas"])
                 if meta["paragraph"] == "required actions"]
    if len(steps) > MAX_EASA_STEPS:
        best = search(collection, question, MAX_EASA_STEPS, where=where)
        wanted = {meta["citation"] for _, meta, _ in best}
        steps = [s for s in steps if s[1]["citation"] in wanted]
    # Sort (1), (2) ... (10) by number, not alphabetically.
    steps.sort(key=lambda s: int(s[1]["paragraph"].strip("()+"))
               if s[1]["paragraph"].startswith("(") else 0)
    return steps


def format_sources(hits):
    """Turn the paragraphs into the text block Claude will read."""
    blocks = []
    for number, (text, meta, _) in enumerate(hits, start=1):
        status = meta["status"].upper()
        easa = meta.get("authority") == "EASA"
        prefix = "EASA AD" if easa else "AD"
        if meta["status"] == "superseded":
            newer = meta["superseded_by"] or "a newer AD, not in our library"
            status += f" (replaced by {prefix} {newer})"
        if meta["status"] == "revised":
            status += (f" (EASA has since issued {meta['newer_revision']})")
        lines = [
            f"<source {number}>",
            f"Authority: {meta.get('authority', 'FAA')}",
            f"Citation: {meta['citation']}",
            f"Heading: {meta['heading']}",
            f"Status: {status}",
            f"Effective date: {meta['effective_date']}",
        ]
        if meta["easa_ads"]:
            lines.append(f"Refers to EASA AD: {meta['easa_ads']}")
        if meta.get("adopted_by"):
            lines.append(f"Adopted by FAA AD: {meta['adopted_by']}")
        if meta.get("text_from", meta["ad_number"]) != meta["ad_number"]:
            lines.append(f"Text taken from: EASA AD {meta['text_from']} "
                         f"(the FAA AD names {meta['ad_number']})")
        lines.append(text.split("\n", 1)[-1])      # drop our header line
        lines.append(f"</source {number}>")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def ask_claude(client, question, hits):
    """Send the question plus the paragraphs to Claude; return its answer."""
    message = (f"AD paragraphs from our library:\n\n{format_sources(hits)}"
               f"\n\nQuestion: {question}")
    # max_tokens is the most Claude may write. Haiku 5.5 "thinks" before
    # answering, and that hidden thinking counts towards the limit too,
    # so leave plenty of room. Short answers still cost only what they use.
    response = client.messages.create(
        model=MODEL,
        max_tokens=16000,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": message}],
    )
    if response.stop_reason == "refusal":
        return "Claude declined to answer this question."
    text = "".join(b.text for b in response.content if b.type == "text")
    if response.stop_reason == "max_tokens":
        text += "\n\n[Answer cut off: Claude reached its length limit.]"
    return text


# The AD numbers Claude writes in its citations, e.g. "AD 2026-17-01"
# (FAA: year-biweekly issue-number) or "EASA AD 2026-0142R1".
FAA_NUMBER = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
EASA_NUMBER = re.compile(r"\b\d{4}-\d{4}(?:R\d+)?\b")


def base_number(ad):
    """'2026-0142R1' -> '2026-0142', so a revision matches its AD."""
    return re.sub(r"R\d+$", "", ad)


def source_list(hits):
    """One entry per AD we showed Claude: name, link and any warnings.

    Built by our own code, not by Claude, so the links and superseded
    warnings are always correct. Both ask.py and the web app use it.
    """
    entries = []
    shown = set()
    for _, meta, _ in hits:
        ad = meta["ad_number"]
        if ad in shown:
            continue
        shown.add(ad)
        name = "EASA AD" if meta.get("authority") == "EASA" else "FAA AD"
        notes = []          # (kind, text): kind is "warning" or "note"
        if meta.get("text_from", ad) != ad:
            notes.append(("note", f"Text shown is from revision "
                          f"{meta['text_from']}; EASA's page for {ad} "
                          "would not open."))
        if meta["status"] == "superseded":
            newer = meta["superseded_by"] or "a newer AD"
            notes.append(("warning", f"Superseded by {name} {newer}."))
        elif meta["status"] == "cancelled":
            notes.append(("warning", "Cancelled by EASA."))
        elif meta["status"] == "revised":
            notes.append(("note", f"EASA has since issued "
                          f"{meta['newer_revision']}; the FAA AD requires "
                          "the revision it names."))
        elif meta["status"] != "current":
            notes.append(("warning", f"Status is '{meta['status']}'."))
        entries.append({"name": name, "ad": ad, "status": meta["status"],
                        "effective": meta["effective_date"],
                        "url": meta["source_url"], "notes": notes})
    return entries


def split_cited(entries, answer_text):
    """Split the source list into ADs Claude cited and ADs it only read.

    Claude reads up to ~25 paragraphs, many from older ADs it ends up
    not using. A planner only needs the ones the answer relies on.
    """
    cited = {base_number(n) for n in FAA_NUMBER.findall(answer_text)}
    cited |= {base_number(n) for n in EASA_NUMBER.findall(answer_text)}
    used = [e for e in entries if base_number(e["ad"]) in cited]
    unused = [e for e in entries if base_number(e["ad"]) not in cited]
    return used, unused


def print_source_list(hits, answer_text):
    """Print the ADs the answer cites, with links and warnings."""
    used, unused = split_cited(source_list(hits), answer_text)
    print("\nSources cited (official text):")
    for e in used:
        print(f"  - {e['name']} {e['ad']} (effective {e['effective']}): "
              f"{e['url']}")
        for kind, text in e["notes"]:
            label = "WARNING" if kind == "warning" else "Note"
            print(f"    {label}: {text}")
    if not used:
        print("  (none)")
    if unused:
        print(f"  Also searched but not cited: "
              f"{', '.join(e['ad'] for e in unused)}")


def answer(collection, client, question):
    hits = retrieve(collection, question)
    if not hits:
        # Nothing close enough: don't even ask Claude, so it can't guess.
        print("\nI could not find anything about this in the AD library.")
    else:
        print("\nThinking...")
        text = ask_claude(client, question, hits)
        print("\n" + text)
        print_source_list(hits, text)
    print(f"\n{DISCLAIMER}")


def main():
    load_dotenv()                          # reads ANTHROPIC_API_KEY from .env
    client = anthropic.Anthropic()
    collection = chromadb.PersistentClient(path=DB_DIR).get_collection(
        COLLECTION)
    print(f"AD copilot ready: {collection.count()} AD paragraphs loaded.")

    while True:
        question = input("\nQuestion (Enter to quit): ").strip()
        if not question:
            break
        try:
            answer(collection, client, question)
        except anthropic.AuthenticationError:
            print("Claude rejected the API key. Check ANTHROPIC_API_KEY in .env.")
        except anthropic.APIConnectionError:
            print("Could not reach Claude. Check your internet connection.")
        except anthropic.APIStatusError as error:
            print(f"Claude API error {error.status_code}: {error.message}")


if __name__ == "__main__":
    main()
