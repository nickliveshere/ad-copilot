"""The AD copilot as a web page (stage 6).

Why we do this:
    ask.py only runs in a Terminal on your own Mac. A recruiter or a
    maintenance planner won't install Python to try it. Streamlit turns a
    Python script into a web page: every st.something(...) line below
    draws one thing on the page (a title, a text box, a button...).
    Streamlit Community Cloud then hosts that page for free, so anyone
    with the link can ask a question.

    The brain is unchanged: app.py reuses ask.py's search and Claude
    call. This file is only the "front desk".

Run it on your Mac with:
    python -m streamlit run app.py
("python -m" makes sure the Streamlit inside .venv is used, not another
copy elsewhere on the Mac, e.g. from Anaconda.)
It opens in your web browser at http://localhost:8501.
"""

import datetime
import hashlib
import os
import sys

# Streamlit Community Cloud runs an older Linux whose built-in SQLite
# (the small database engine inside ChromaDB) is too old for ChromaDB.
# pysqlite3-binary ships a newer one; swap it in before chromadb loads.
# On your Mac this package isn't installed and nothing changes.
try:
    __import__("pysqlite3")
    sys.modules["sqlite3"] = sys.modules.pop("pysqlite3")
except ImportError:
    pass

import anthropic
import chromadb
import streamlit as st
from dotenv import load_dotenv

import ask
import build_index

# --- Cost control ----------------------------------------------------
# Every question costs a fraction of a cent of YOUR Claude credit. A
# public link could be shared anywhere, so we put three brakes on it:
#   1. each visitor may ask a few questions per visit,
#   2. the whole app answers at most DAILY_LIMIT questions a day,
#   3. the same question asked again is answered from memory (free).
# The real safety net is the monthly spend limit you set in the
# Anthropic Console: even a bug here can't spend past it.
QUESTIONS_PER_VISIT = 5
DAILY_LIMIT = 100
MAX_QUESTION_LENGTH = 400     # characters

EXAMPLES = [
    "What do I have to do about damage to the main landing gear support rib 5?",
    "Which ADs cover the oxygen masks?",
    "What inspections are required on the bulk cargo door?",
]

st.set_page_config(page_title="A320 AD Copilot", page_icon="✈️")


# --- Things we set up once and share between all visitors -------------
# @st.cache_resource means "run this once, then reuse the result", so
# the database is opened (or built) once, not on every click.

@st.cache_resource(show_spinner="First start: building the AD search "
                   "index. This takes a few minutes, once...")
def load_collection():
    client = chromadb.PersistentClient(path=ask.DB_DIR)
    names = [c.name for c in client.list_collections()]
    if ask.COLLECTION not in names:
        # On Streamlit Cloud there is no chroma_db/ folder yet (it isn't
        # on GitHub), so build it from data/chunks.jsonl.
        build_index.build(client, report=lambda line: None)
    return client.get_collection(ask.COLLECTION)


def find_api_key():
    """Return the Claude API key, or None if it isn't set anywhere."""
    try:
        # On Streamlit Cloud the key lives in the app's "Secrets" box,
        # never in the code or on GitHub.
        return st.secrets["ANTHROPIC_API_KEY"].strip()
    except Exception:
        load_dotenv()                   # on your Mac: reads .env
        return os.environ.get("ANTHROPIC_API_KEY", "").strip() or None


@st.cache_resource
def load_claude(api_key):
    # The key is an argument, so if it changes the app makes a new
    # client instead of reusing one made with an old (or missing) key.
    return anthropic.Anthropic(api_key=api_key)


@st.cache_resource
def daily_counter():
    """One shared tally of questions answered today, for all visitors."""
    return {"date": None, "count": 0}


def daily_limit_reached():
    counter = daily_counter()
    today = datetime.date.today().isoformat()
    if counter["date"] != today:            # a new day: reset the tally
        counter["date"], counter["count"] = today, 0
    return counter["count"] >= DAILY_LIMIT


def count_question():
    daily_counter()["count"] += 1


# @st.cache_data remembers results: the same question (same wording)
# gets the stored answer without calling Claude again. Arguments that
# start with "_" are not part of the memory key.
#
# search_version is a fingerprint of ask.py. When we change how the
# search works, the fingerprint changes, so old remembered answers are no
# longer used (otherwise a fix would only show after a full reboot).
SEARCH_VERSION = hashlib.sha256(open(ask.__file__, "rb").read()).hexdigest()


@st.cache_data(ttl=7 * 24 * 3600, show_spinner=False)
def get_answer(question, search_version, _collection, _client):
    hits = ask.retrieve(_collection, question)
    if not hits:
        return None, []
    count_question()                    # only real Claude calls count
    return ask.ask_claude(_client, question, hits), hits


# --- The page ----------------------------------------------------------

def show_source(entry):
    st.markdown(f"**{entry['name']} {entry['ad']}** "
                f"(effective {entry['effective']}) · "
                f"[official text]({entry['url']})")
    for kind, text in entry["notes"]:
        if kind == "warning":
            st.warning(text, icon="⚠️")
        else:
            st.info(text, icon="ℹ️")


def main():
    st.title("✈️ A320 Airworthiness Directive Copilot")
    st.caption("Ask a question about FAA and EASA Airworthiness Directives "
               "for the Airbus A318/A319/A320/A321. Every answer cites the "
               "AD paragraph it comes from.")
    st.error("**Learning project only.** Not for real maintenance or "
             "airworthiness decisions. Always read the official AD.",
             icon="🛑")

    api_key = find_api_key()
    if not api_key:
        st.error("No Claude API key found. App owner: add ANTHROPIC_API_KEY "
                 "in the app's Settings > Secrets (or .env on your Mac).")
        st.stop()
    collection = load_collection()
    client = load_claude(api_key)

    st.session_state.setdefault("asked", 0)
    st.session_state.setdefault("question", "")

    st.write("Try an example:")
    columns = st.columns(len(EXAMPLES))
    for column, example in zip(columns, EXAMPLES):
        if column.button(example, width="stretch"):
            st.session_state.question = example

    with st.form("ask"):
        question = st.text_area("Your question", key="question",
                                max_chars=MAX_QUESTION_LENGTH, height=80)
        submitted = st.form_submit_button("Ask", type="primary")

    if submitted and question.strip():
        if st.session_state.asked >= QUESTIONS_PER_VISIT:
            st.warning(f"You've asked {QUESTIONS_PER_VISIT} questions this "
                       "visit. Thanks for trying it! Reload the page later "
                       "to ask more.")
            return
        if daily_limit_reached():
            st.warning("The copilot has reached its daily question limit. "
                       "Please try again tomorrow.")
            return
        st.session_state.asked += 1
        with st.spinner("Searching the AD library and asking Claude..."):
            try:
                text, hits = get_answer(question.strip(), SEARCH_VERSION,
                                        collection, client)
            except anthropic.AuthenticationError:
                st.error("Claude rejected the API key (app owner: check "
                         "the Secrets setting).")
                return
            except anthropic.APIConnectionError:
                st.error("Could not reach Claude. Please try again.")
                return
            except anthropic.APIStatusError as error:
                st.error(f"Claude API error {error.status_code}. "
                         "Please try again later.")
                return

        if text is None:
            st.info("I could not find anything about this in the AD library.")
        else:
            st.subheader("Answer")
            st.markdown(text)
            used, unused = ask.split_cited(ask.source_list(hits), text)
            st.subheader("Sources cited")
            if not used:
                st.write("The answer cites no AD.")
            for entry in used:
                show_source(entry)
            if unused:
                with st.expander(f"Also searched, not cited ({len(unused)})"):
                    for entry in unused:
                        show_source(entry)

    st.divider()
    st.caption(f"{collection.count():,} AD paragraphs indexed. "
               "FAA text: Federal Register. " + ask.DISCLAIMER.split("\n")[1]
               + " Answers by Claude (Anthropic).")


main()
