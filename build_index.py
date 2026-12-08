"""Load the AD paragraphs into ChromaDB, our searchable database.

Why we do this:
    A normal search only finds exact words. If a planner asks about
    "cracks near the cargo door", the AD might say "fatigue damage at
    the bulk cargo door corner". ChromaDB turns every paragraph into an
    "embedding": a list of 384 numbers that captures its meaning. Texts
    with similar meaning get similar numbers, so the search finds the
    right paragraph even when the words differ.

    ChromaDB has a small built-in embedding model (all-MiniLM-L6-v2).
    It runs on your own computer, free, no API key. The first run
    downloads it (about 80 MB), so that run is slower.

What this script produces:
    chroma_db/   a folder holding the database (not uploaded to GitHub;
                 anyone can rebuild it in a minute with this script)

Run it with (after chunk_ads.py):
    python build_index.py
"""

import json
from pathlib import Path

import chromadb                 # the vector database

CHUNKS_FILE = Path("data") / "chunks.jsonl"
DB_DIR = "chroma_db"
COLLECTION = "ad_paragraphs"    # a "collection" is like a table
BATCH_SIZE = 200                # add paragraphs 200 at a time


def build(client, report=print):
    """Load every chunk into a fresh collection and return it.

    app.py calls this too, so the web version can build its own index
    the first time it starts (the chroma_db/ folder is not on GitHub).
    """
    # Read every line of chunks.jsonl back into a Python dictionary.
    lines = CHUNKS_FILE.read_text(encoding="utf-8").splitlines()
    chunks = [json.loads(line) for line in lines if line.strip()]

    # Start fresh each time, so a refreshed AD library never leaves
    # old paragraphs behind.
    if COLLECTION in [c.name for c in client.list_collections()]:
        client.delete_collection(COLLECTION)
    # "cosine" compares the direction of the embeddings: the usual
    # choice for comparing meaning.
    collection = client.create_collection(
        COLLECTION, metadata={"hnsw:space": "cosine"})

    for start in range(0, len(chunks), BATCH_SIZE):
        batch = chunks[start:start + BATCH_SIZE]
        collection.add(
            ids=[c["id"] for c in batch],
            documents=[c["text"] for c in batch],
            metadatas=[c["metadata"] for c in batch],
        )
        report(f"  added {start + len(batch)} of {len(chunks)}")
    return collection


def main():
    # Open (or create) the database folder on disk.
    client = chromadb.PersistentClient(path=DB_DIR)
    collection = build(client)
    print(f"Done: {collection.count()} paragraphs in '{COLLECTION}' ({DB_DIR}/)")


if __name__ == "__main__":
    main()
