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
import html
import json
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

REPO_URL = "https://github.com/nickliveshere/ad-copilot"

st.set_page_config(page_title="A320 AD Copilot", page_icon="✈️",
                   layout="centered")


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


# --- The look of the page ----------------------------------------------
# Colours and fonts live in .streamlit/config.toml. The CSS below adds
# the finishing touches Streamlit has no setting for: the blue banner at
# the top, the "cards" for each AD, and the coloured status badges.
# CSS is the language web pages use for styling: each block says
# "things with this class name get these colours/sizes".

CSS = """
<style>
.block-container { padding-top: 2.2rem; max-width: 860px; }

/* The banner at the top */
.hero {
  background: linear-gradient(135deg, #0B1F3A 0%, #12366B 60%, #1D4ED8 100%);
  color: #FFFFFF; border-radius: 14px; padding: 28px 30px 24px;
  margin-bottom: 14px; box-shadow: 0 6px 20px rgba(11, 31, 58, 0.18);
}
.hero-kicker { font-size: 0.78rem; letter-spacing: 0.08em;
  text-transform: uppercase; color: #A9C1E8; font-weight: 600; }
.hero-title { font-size: 2.1rem; font-weight: 700; line-height: 1.15;
  margin: 6px 0 8px; }
.hero-text { color: #D6E2F5; font-size: 1.02rem; margin: 0 0 16px; }
.hero-stats { display: flex; gap: 10px; flex-wrap: wrap; }
.hero-stats span { background: rgba(255, 255, 255, 0.12);
  border: 1px solid rgba(255, 255, 255, 0.18); border-radius: 999px;
  padding: 4px 12px; font-size: 0.85rem; color: #FFFFFF; }
.hero-stats b { font-weight: 700; }

/* The slim "learning project" notice */
.notice { background: #FFF7E6; border: 1px solid #F5D08A; color: #7A4B00;
  border-radius: 10px; padding: 9px 14px; font-size: 0.9rem;
  margin-bottom: 18px; }

/* Small grey labels above each section */
.section-label { font-size: 0.78rem; font-weight: 600; color: #5B6B82;
  text-transform: uppercase; letter-spacing: 0.06em; margin: 4px 0 6px; }

/* Example questions as rounded "chips" */
.st-key-examples button { border-radius: 999px; background: #FFFFFF;
  border: 1px solid #D5DDEA; color: #12366B; font-size: 0.88rem;
  min-height: 3.2rem; }
.st-key-examples button * { white-space: normal !important;
  overflow: visible !important; text-overflow: clip !important; }
.st-key-examples button { height: 100%; padding: 8px 14px; }
.st-key-examples button:hover { border-color: #1D4ED8; color: #1D4ED8; }

/* White question box */
.stTextArea textarea { background: #FFFFFF; }

/* The answer box */
.st-key-answer { background: #FFFFFF; }

/* One card per AD in the source list */
.src-card { background: #FFFFFF; border: 1px solid #D5DDEA;
  border-left: 5px solid #16A34A; border-radius: 10px;
  padding: 12px 16px; margin-bottom: 10px; }
.src-card.superseded, .src-card.cancelled { border-left-color: #DC2626; }
.src-card.revised { border-left-color: #D97706; }
.src-top { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.src-num { font-weight: 700; font-size: 1.02rem; color: #0F1B2D; }
.tag { font-size: 0.72rem; font-weight: 700; border-radius: 6px;
  padding: 2px 8px; letter-spacing: 0.04em; }
.tag.faa { background: #E0EAFF; color: #1D4ED8; }
.tag.easa { background: #EDE7FF; color: #5B21B6; }
.tag.current { background: #DCFCE7; color: #166534; }
.tag.superseded, .tag.cancelled { background: #FEE2E2; color: #991B1B; }
.tag.revised { background: #FEF3C7; color: #92400E; }
.src-meta { color: #5B6B82; font-size: 0.88rem; margin-top: 4px; }
.src-meta a { color: #1D4ED8; text-decoration: none; font-weight: 600; }
.src-note { font-size: 0.86rem; margin-top: 6px; padding: 5px 10px;
  border-radius: 6px; }
.src-note.warning { background: #FEF2F2; color: #991B1B; }
.src-note.note { background: #F1F5F9; color: #334155; }

.footer { color: #6B7A90; font-size: 0.8rem; text-align: center;
  margin-top: 28px; line-height: 1.6; }
</style>
"""

# Words shown on each AD's status badge
STATUS_LABELS = {"current": "Current", "superseded": "Superseded",
                 "cancelled": "Cancelled", "revised": "Revised since"}


@st.cache_data
def library_counts():
    """How many ADs and paragraphs are in the library (for the banner)."""
    with open("data/ad_index.json") as f:
        faa = len(json.load(f))
    with open("data/easa_index.json") as f:
        easa = len(json.load(f))
    with open(build_index.CHUNKS_FILE) as f:
        paragraphs = sum(1 for line in f if line.strip())
    return faa, easa, paragraphs


def show_header():
    faa, easa, paragraphs = library_counts()
    st.markdown(f"""
<div class="hero">
  <div class="hero-kicker">✈ Airbus A318 · A319 · A320 · A321</div>
  <div class="hero-title">Airworthiness Directive Copilot</div>
  <p class="hero-text">Ask a question in plain English. The answer comes
  only from official FAA and EASA AD text, and every point cites the AD
  paragraph it comes from.</p>
  <div class="hero-stats">
    <span><b>{faa}</b> FAA ADs</span>
    <span><b>{easa}</b> EASA ADs</span>
    <span><b>{paragraphs:,}</b> paragraphs searched</span>
  </div>
</div>
<div class="notice">⚠️ <b>Learning project.</b> Not for real maintenance
or airworthiness decisions. Always check the official AD.</div>
""", unsafe_allow_html=True)


def show_sidebar():
    with st.sidebar:
        st.markdown("### About")
        st.markdown(
            "An **Airworthiness Directive (AD)** is a legally binding order "
            "from an aviation authority to inspect, repair or modify an "
            "aircraft when a safety problem is found. Planners must track "
            "every AD that applies to each aircraft.")
        st.markdown("### How it works")
        st.markdown(
            "1. **Search**: finds the most relevant AD paragraphs by "
            "meaning and by exact terms (part numbers, rib numbers).\n"
            "2. **Answer**: Claude writes an answer using *only* those "
            "paragraphs and cites each one.\n"
            "3. **Check**: the source list and superseded warnings are "
            "built by plain code, not AI, so they are always exact.")
        st.markdown("### Status badges")
        st.markdown(
            ":green-badge[Current] in force  \n"
            ":orange-badge[Revised since] EASA issued a newer revision  \n"
            ":red-badge[Superseded] replaced by a newer AD  \n"
            ":red-badge[Cancelled] withdrawn by EASA")
        st.markdown("### Limits")
        st.caption(f"{QUESTIONS_PER_VISIT} questions per visit, "
                   f"{DAILY_LIMIT} per day for everyone. Repeated "
                   "questions are answered from memory.")
        st.markdown(f"[Source code on GitHub]({REPO_URL})")


def source_card(entry):
    """One AD as a small card: authority, number, status, date, link."""
    status = entry.get("status", "current")
    css = status if status in STATUS_LABELS else "superseded"
    authority = "easa" if entry["name"].startswith("EASA") else "faa"
    notes = "".join(
        f'<div class="src-note {kind}">{html.escape(text)}</div>'
        for kind, text in entry["notes"])
    return f"""
<div class="src-card {css}">
  <div class="src-top">
    <span class="tag {authority}">{authority.upper()}</span>
    <span class="src-num">AD {html.escape(entry['ad'])}</span>
    <span class="tag {css}">{STATUS_LABELS.get(status, html.escape(status))}</span>
  </div>
  <div class="src-meta">Effective {html.escape(entry['effective'])} ·
    <a href="{html.escape(entry['url'], quote=True)}" target="_blank">
    Official text ↗</a></div>
  {notes}
</div>"""


def show_sources(entries):
    st.markdown("".join(source_card(e) for e in entries),
                unsafe_allow_html=True)


def show_answer(text, hits):
    with st.container(border=True, key="answer"):
        st.markdown('<div class="section-label">Answer</div>',
                    unsafe_allow_html=True)
        st.markdown(text)

    used, unused = ask.split_cited(ask.source_list(hits), text)
    st.markdown(f'<div class="section-label">Sources cited ({len(used)})'
                '</div>', unsafe_allow_html=True)
    if not used:
        st.write("The answer cites no AD.")
    show_sources(used)
    if unused:
        with st.expander(f"Also searched, not cited ({len(unused)})"):
            show_sources(unused)


def main():
    st.markdown(CSS, unsafe_allow_html=True)
    show_sidebar()
    show_header()

    api_key = find_api_key()
    if not api_key:
        st.error("No Claude API key found. App owner: add ANTHROPIC_API_KEY "
                 "in the app's Settings > Secrets (or .env on your Mac).")
        st.stop()
    collection = load_collection()
    client = load_claude(api_key)

    st.session_state.setdefault("asked", 0)
    st.session_state.setdefault("question", "")

    st.markdown('<div class="section-label">Try an example</div>',
                unsafe_allow_html=True)
    with st.container(key="examples"):
        columns = st.columns(len(EXAMPLES))
        for column, example in zip(columns, EXAMPLES):
            if column.button(example, width="stretch"):
                st.session_state.question = example

    with st.form("ask"):
        question = st.text_area(
            "Your question", key="question", max_chars=MAX_QUESTION_LENGTH,
            height=90, placeholder="e.g. What inspections are required on "
            "the slat tracks?")
        submitted = st.form_submit_button("Ask the copilot", type="primary",
                                          icon=":material/send:")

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
            show_answer(text, hits)

    st.markdown(f"""
<div class="footer">
  FAA text: Federal Register · {html.escape(ask.DISCLAIMER.split(chr(10))[1])}<br>
  Answers by Claude (Anthropic) · <a href="{REPO_URL}" target="_blank">
  Source code</a>
</div>""", unsafe_allow_html=True)


main()
