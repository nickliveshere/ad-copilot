"""Ask the AD copilot a question and get a plain-English answer with citations.

This is the full "RAG" loop (Retrieval-Augmented Generation):
    1. Retrieve: search.py's search finds the AD paragraphs that best
       match the question (ChromaDB, on your own computer).
    2. Augment:  we paste those paragraphs into the message to Claude,
       with strict rules: answer ONLY from them and cite each one.
    3. Generate: Claude writes the answer, e.g.
       "Inspect the door frame for cracks (AD 2026-17-01, para (g))."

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

import anthropic
import chromadb
from dotenv import load_dotenv

DB_DIR = "chroma_db"
COLLECTION = "ad_paragraphs"
MODEL = "claude-haiku-5-5"   # fast and cheap for testing; Sonnet later
RESULTS = 8                  # how many paragraphs Claude gets to read
MIN_MATCH = 0.30             # below this, a paragraph is "not about it"
NEWER_AD_PARAGRAPHS = 3      # extra paragraphs pulled from a newer AD
ACTIONS_PARAGRAPH = "(g)"    # in FAA ADs, (g) holds the required actions

DISCLAIMER = ("Learning project only: NOT for real maintenance or "
              "airworthiness decisions. Always read the official AD.")

# The "system prompt": standing rules Claude follows for every question.
SYSTEM_PROMPT = """You help aviation maintenance planners understand FAA \
Airworthiness Directives (ADs) for the Airbus A320 family.

Rules:
1. Answer ONLY from the AD paragraphs provided in the message. Do not use \
outside knowledge about aircraft, ADs or regulations.
2. After every fact, cite its source in brackets exactly like this: \
(AD 2026-17-01, para (g)). For a summary chunk write (AD 2026-17-01, summary).
3. If a paragraph is marked SUPERSEDED, say clearly that the AD was \
replaced and by which AD, and that the newer AD is the one to follow.
4. Many FAA ADs contain no work steps themselves: paragraph (g) just says \
"comply with EASA AD xxxx". When that is the case, say so plainly: name the \
EASA AD that holds the work steps, cite the FAA paragraph that says so, and \
explain that EASA (the European regulator for Airbus) publishes those steps.
5. If the paragraphs do not answer the question, say "I could not find \
this in the AD library" and stop. Never guess.
6. Write in plain English for a beginner: short sentences, explain \
jargon briefly. Keep it under about 250 words."""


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


def retrieve(collection, question):
    """Find the paragraphs worth showing Claude."""
    hits = [h for h in search(collection, question, RESULTS)
            if h[2] >= MIN_MATCH]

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

    # A question like "what do I have to do?" often matches the AD's
    # description of the problem, not its list of actions. So for every
    # AD we found, always add its paragraph (g), "Required Actions".
    ads = []
    for _, meta, _ in hits:
        if meta["ad_number"] not in ads:
            ads.append(meta["ad_number"])
    for ad in ads:
        found = collection.get(where={"$and": [
            {"ad_number": ad}, {"paragraph": ACTIONS_PARAGRAPH}]})
        for text, meta in zip(found["documents"], found["metadatas"]):
            if meta["citation"] not in have:
                hits.append((text, meta, 0.0))
                have.add(meta["citation"])
    return hits


def format_sources(hits):
    """Turn the paragraphs into the text block Claude will read."""
    blocks = []
    for number, (text, meta, _) in enumerate(hits, start=1):
        status = meta["status"].upper()
        if meta["status"] == "superseded":
            status += f" (replaced by AD {meta['superseded_by']})"
        lines = [
            f"<source {number}>",
            f"Citation: {meta['citation']}",
            f"Heading: {meta['heading']}",
            f"Status: {status}",
            f"Effective date: {meta['effective_date']}",
        ]
        if meta["easa_ads"]:
            lines.append(f"Refers to EASA AD: {meta['easa_ads']}")
        lines.append(text.split("\n", 1)[-1])      # drop our header line
        lines.append(f"</source {number}>")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def ask_claude(client, question, hits):
    """Send the question plus the paragraphs to Claude; return its answer."""
    message = (f"AD paragraphs from our library:\n\n{format_sources(hits)}"
               f"\n\nQuestion: {question}")
    response = client.messages.create(
        model=MODEL,
        max_tokens=2000,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": message}],
    )
    if response.stop_reason == "refusal":
        return "Claude declined to answer this question."
    return "".join(b.text for b in response.content if b.type == "text")


def print_source_list(hits):
    """List each AD used, with its official link and any warnings.

    This part is printed by our own code, not by Claude, so the links
    and superseded warnings are always correct.
    """
    print("\nSources (official FAA text):")
    shown = set()
    for _, meta, _ in hits:
        ad = meta["ad_number"]
        if ad in shown:
            continue
        shown.add(ad)
        print(f"  - AD {ad} (effective {meta['effective_date']}): "
              f"{meta['source_url']}")
        if meta["status"] == "superseded":
            print(f"    WARNING: superseded by AD {meta['superseded_by']}.")
        elif meta["status"] != "current":
            print(f"    WARNING: status is '{meta['status']}'.")
        if meta["easa_ads"]:
            print(f"    Note: details may be in EASA AD {meta['easa_ads']}.")


def answer(collection, client, question):
    hits = retrieve(collection, question)
    if not hits:
        # Nothing close enough: don't even ask Claude, so it can't guess.
        print("\nI could not find anything about this in the AD library.")
    else:
        print("\nThinking...")
        print("\n" + ask_claude(client, question, hits))
        print_source_list(hits)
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
