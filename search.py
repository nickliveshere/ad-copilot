"""Ask the AD library a question and see the best-matching paragraphs.

This is the "Retrieve" step of the copilot. In stage 4 Claude will read
these same paragraphs and write an answer that cites them. For now we
just print them, so we can check the search finds the right ones.

Run it with:
    python search.py
Then type a question, e.g.  cracks at the bulk cargo door
Press Enter on an empty line to quit.
"""

import chromadb

DB_DIR = "chroma_db"
COLLECTION = "ad_paragraphs"
RESULTS = 5                     # how many paragraphs to show


def show(results):
    # Chroma returns lists inside lists (one list per question asked).
    documents = results["documents"][0]
    metadatas = results["metadatas"][0]
    distances = results["distances"][0]

    for rank, (text, meta, distance) in enumerate(
            zip(documents, metadatas, distances), start=1):
        # Distance 0 = identical meaning; 1 = unrelated. Show a score
        # where higher is better, which is easier to read.
        score = 1 - distance
        print(f"\n{rank}. {meta['citation']}  -  {meta['heading']}"
              f"   (match {score:.2f})")
        print(f"   Effective {meta['effective_date']}  |  {meta['subject']}")

        # Safety warnings, the way a planner would want them.
        prefix = "EASA AD" if meta.get("authority") == "EASA" else "AD"
        if meta["status"] == "superseded":
            print(f"   WARNING: superseded by {prefix} "
                  f"{meta['superseded_by'] or 'a newer AD'}."
                  " Check the newer AD.")
        elif meta["status"] == "revised":
            print(f"   Note: EASA has since issued {meta['newer_revision']}.")
        elif meta["status"] != "current":
            print(f"   WARNING: status is '{meta['status']}'.")
        if meta.get("adopted_by"):
            print(f"   Adopted in the US by FAA AD {meta['adopted_by']}.")
        if meta["easa_ads"]:
            print(f"   Note: this AD refers to EASA AD {meta['easa_ads']};"
                  " the detailed actions may be in the EASA AD.")

        body = text.split("\n", 1)[-1]          # drop our header line
        snippet = " ".join(body.split())[:400]  # first 400 characters
        print(f"   \"{snippet}...\"")
        print(f"   Official source: {meta['source_url']}")


def main():
    client = chromadb.PersistentClient(path=DB_DIR)
    collection = client.get_collection(COLLECTION)
    print(f"{collection.count()} AD paragraphs loaded.")

    while True:
        question = input("\nQuestion (Enter to quit): ").strip()
        if not question:
            break
        results = collection.query(query_texts=[question], n_results=RESULTS)
        show(results)


if __name__ == "__main__":
    main()
