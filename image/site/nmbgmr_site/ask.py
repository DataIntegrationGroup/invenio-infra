""""Ask the library": answers to plain-language questions from the Bureau's publications,
written by Gemini on Vertex AI and citing the passages they come from.

    POST /api/nmbgmr/ask   {"question": "..."}
      -> {"answer": "... [1] ... [3]", "sources": [{n, id, title, ..., page, url}], "model": "..."}
    GET  /ask              the page (templates/nmbgmr_site/ask.html)

Signed-in users only: the page sends anonymous visitors to the login form (and back), and
the API answers them 401. Each question costs a Gemini call, so the per-hour limit is per
account, with the site-wide daily limit on top.

1. Retrieval is ours. Gemini first turns the question into a search plan (names that must
   appear, e.g. "Socorro"; concepts with the words reports use, e.g. "depth to water" for
   "how deep"); the records search (same permission filter as the site) runs it over titles,
   descriptions and PDF text, falling back to the question's own words, and the search
   engine highlights the best passages of the top records.
2. Each passage is numbered; full-text passages are located in their PDF (fulltext.locate)
   so a citation opens the right page.
3. Gemini gets only those passages and must cite them as [n]; it is told to say when they
   don't answer the question. Nothing outside the repository is used.

Gemini is called through the Vertex AI REST API with the pod's own Google identity (GKE
Workload Identity: a token from the metadata server), so there's no key to manage; the
Kubernetes service account needs roles/aiplatform.user (envs/prod/app). Settings:

    NMBGMR_ASK_ENABLED      off unless set (Terraform: ask_enabled)
    NMBGMR_ASK_MODELS       Gemini model IDs to try in order; the first one the project can
                            use is remembered (a model not enabled for the project 404s)
    NMBGMR_ASK_LOCATION     Vertex location ("global" serves the current Gemini models)
    NMBGMR_ASK_PROJECT      Google Cloud project (default: the metadata server's)
    NMBGMR_ASK_DAILY_LIMIT  questions per day, whole site (cost guard)
    NMBGMR_ASK_HOURLY_LIMIT questions per hour per account
"""

import datetime
import html
import json
import logging
import sys
import re
import threading
import time

import requests
from flask import current_app, g, jsonify, redirect, render_template, request, url_for
from flask_login import current_user
from invenio_cache import current_cache
from invenio_rdm_records.proxies import current_rdm_records_service
from invenio_search.engine import dsl

from . import catalog, fulltext

DEFAULT_MODELS = ["gemini-3-flash", "gemini-3-flash-preview", "gemini-2.5-flash"]  # see invenio.cfg
MAX_QUESTION = 500
TOP_RECORDS = 6
PASSAGES_PER_RECORD = 3
FRAGMENT_CHARS = 700
METADATA = "http://metadata.google.internal/computeMetadata/v1/"

_STOP = set("""a an and are as at be been but by can could did do does for from had has have how i in into is it
its many may me might more most much my near no not of on or our should so some such than that the their them then
there these they this those to was we were what when where which while who whom why will with would you your about
tell know any all also between there's what's""".split())

# Its own logger at INFO, to the pod's stderr (Cloud Logging): Flask's app logger drops
# INFO, and every question should leave a line ("nmbgmr ask: ...").
log = logging.getLogger("nmbgmr.ask")
if not log.handlers:
    _h = logging.StreamHandler(sys.stderr)
    _h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(_h)
    log.setLevel(logging.INFO)
    log.propagate = False

_lock = threading.Lock()
_token = {"value": None, "exp": 0}
_state = {"model": None, "project": None}


class AskError(Exception):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


def enabled():
    return bool(current_app.config.get("NMBGMR_ASK_ENABLED"))


# ---------------------------------------------------------------------------- retrieval


def _terms(question):
    words = re.findall(r"[\w'.-]+", question.lower())
    return [w.strip(".'-") for w in words if w.strip(".'-") and w.strip(".'-") not in _STOP]


def _words_query(text):
    """The question's own words (no plan)."""
    fields = ["metadata.title^3", "metadata.description^2", "metadata.subjects.subject^2",
              f"{fulltext.SOURCE_PATH}^1"]
    return dsl.Q("bool", should=[
        # Records where every word of the question appears somewhere (title, abstract or
        # PDF text) rank first: "Abo Formation" must find the Abo, not any formation.
        dsl.Q("multi_match", query=text, type="cross_fields", operator="and", boost=4, fields=fields),
        # Words next to each other ("Santa Fe Group") count for more.
        dsl.Q("multi_match", query=text, type="phrase", slop=2, boost=4,
              fields=["metadata.title", "metadata.description", fulltext.SOURCE_PATH]),
        # Most of the words, for questions no record matches in full.
        dsl.Q("multi_match", query=text, type="best_fields", operator="or", minimum_should_match="2<75%",
              fields=fields + ["custom_fields.nmbgmr:counties^2", "custom_fields.nmbgmr:quadrangles^2"]),
    ], minimum_should_match=1)


_PHRASE_FIELDS = ["metadata.title^3", "metadata.description^2", "metadata.subjects.subject^2",
                  f"{fulltext.SOURCE_PATH}^1"]


def _plan_query(plan):
    """From plan_search(): every named place/unit must appear; concepts (with synonyms) rank."""
    must = [dsl.Q("bool", should=[
        dsl.Q("multi_match", query=name, type="phrase", fields=_PHRASE_FIELDS),
        dsl.Q("terms", **{"custom_fields.nmbgmr:counties": [name, name.replace(" County", "")]}),
        dsl.Q("term", **{"custom_fields.nmbgmr:quadrangles": name}),
    ], minimum_should_match=1) for name in plan["required"]]
    should = [dsl.Q("multi_match", query=c, type="phrase", slop=1, fields=_PHRASE_FIELDS) for c in plan["concepts"]]
    # A name in the title, abstract or the record's counties/quadrangles means the
    # publication is about that place, not just mentioning it somewhere in the text.
    for name in plan["required"]:
        should += [
            dsl.Q("multi_match", query=name, type="phrase", boost=3,
                  fields=["metadata.title^2", "metadata.description", "metadata.subjects.subject"]),
            dsl.Q("terms", boost=3, **{"custom_fields.nmbgmr:counties": [name, name.replace(" County", "")]}),
            # term takes its boost inside the field ({"field": {"value", "boost"}}), unlike terms
            dsl.Q("term", **{"custom_fields.nmbgmr:quadrangles": {"value": name, "boost": 3}}),
        ]
    if plan["concepts"]:
        should.append(dsl.Q("multi_match", query=" ".join(plan["concepts"]), type="best_fields",
                            operator="or", fields=_PHRASE_FIELDS))
    return dsl.Q("bool", must=must, should=should, minimum_should_match=0 if must else 1)


def _search_error(e):
    """The search engine's reason for rejecting a query, as short as possible."""
    info = getattr(e, "info", None)
    try:
        causes = info["error"]["root_cause"] if isinstance(info, dict) else None
        if causes:
            return "; ".join(f"{c.get('type')}: {c.get('reason')}" for c in causes)[:600]
    except Exception:  # noqa: BLE001
        pass
    return f"{e.__class__.__name__}: {str(e)[:600]}"


def retrieve(question, plan=None):
    """The question's best passages: [{n, id, title, series, number, year, text, key, page}].
    With a plan (plan_search) the search uses its names and concepts; without, the
    question's words."""
    if plan and (plan["required"] or plan["concepts"]):
        query = _plan_query(plan)
    else:
        terms = _terms(question)
        if not terms:
            return []
        query = _words_query(" ".join(terms))
    s = current_rdm_records_service._search(
        "search", g.identity, {"q": "", "sort": "bestmatch", "page": 1, "size": TOP_RECORDS}, None,
        permission_action="read_deleted",
    ).query(query).sort("_score").source(includes=catalog.LIST_FIELDS)
    hl = {"fragment_size": FRAGMENT_CHARS, "number_of_fragments": PASSAGES_PER_RECORD, "no_match_size": 0,
          "order": "score"}
    response = fulltext.execute_highlighted(s, hl, {"pre_tags": ["<mark>"], "post_tags": ["</mark>"]})
    if response is None:
        try:
            response = s.execute()
        except Exception as e:  # noqa: BLE001
            if plan is None:
                raise
            # The planned query was rejected: say why, and use the question's words.
            log.warning("nmbgmr ask: planned search failed (%s): %s", plan, _search_error(e))
            return retrieve(question)

    passages = []
    for h in response.hits:
        card = catalog.card(h.to_dict())
        frags = (h.meta.to_dict().get("highlight") or {}).get(fulltext.SOURCE_PATH) or []
        base = {k: card[k] for k in ("id", "title", "series", "number", "year", "url")}
        for frag in frags:
            frag = " ".join(frag.replace("<mark>", "").replace("</mark>", "").split())
            where = fulltext.locate(h.id, frag)
            passages.append({**base, "text": frag, "key": where[0] if where else None,
                             "page": where[1] if where else None})
        if not frags:
            # No passage from the PDF: the description (abstract) stands in.
            desc = " ".join(re.sub(r"<[^>]+>", " ", html.unescape(card["description"])).split())
            if desc:
                passages.append({**base, "text": desc[:1500], "key": None, "page": None})
    for i, p in enumerate(passages, 1):
        p["n"] = i
        p["link"] = fulltext.page_url(p["id"], p["key"], p["page"]) if p["page"] else p["url"]
    return passages


# ---------------------------------------------------------------------------- Gemini


def _metadata(path):
    r = requests.get(METADATA + path, headers={"Metadata-Flavor": "Google"}, timeout=3)
    r.raise_for_status()
    return r


def _access_token():
    with _lock:
        if _token["value"] and time.time() < _token["exp"] - 120:
            return _token["value"]
    try:
        d = _metadata("instance/service-accounts/default/token").json()
    except Exception as e:  # noqa: BLE001
        raise AskError(f"no Google credentials in this pod ({e.__class__.__name__})", 503)
    with _lock:
        _token.update(value=d["access_token"], exp=time.time() + int(d.get("expires_in", 300)))
    return d["access_token"]


def _project():
    cfg = current_app.config.get("NMBGMR_ASK_PROJECT")
    if cfg:
        return cfg
    if not _state["project"]:
        try:
            _state["project"] = _metadata("project/project-id").text.strip()
        except Exception as e:  # noqa: BLE001
            raise AskError(f"unknown Google Cloud project ({e.__class__.__name__})", 503)
    return _state["project"]


SYSTEM = """You answer questions for the New Mexico Bureau of Geology and Mineral Resources (NMBGMR) data \
repository, using ONLY the numbered passages from Bureau publications given with each question.

Rules:
- Base every statement on the passages. Cite each one with its number in square brackets, e.g. [2] or [1][4], \
right after the statement it supports.
- If the passages don't answer the question, say so plainly in one or two sentences and suggest what to search \
for instead. Do not answer from general knowledge.
- Be concise: at most about 200 words, plain prose; short "- " bullet lists are fine. No headings, no markdown \
bold or links.
- Name the publication (series and number) when it helps, e.g. "Bulletin 163 [3]".
- Passages are extracted from PDFs and may contain broken lines, tables or OCR noise; ignore what you can't read."""


def _prompt(question, passages):
    blocks = []
    for p in passages:
        label = " ".join(x for x in [p["series"] or "", p["number"] or ""] if x).strip()
        head = f"[{p['n']}] {p['title']}" + (f" ({label}, {p['year']})" if label else f" ({p['year']})")
        if p["page"]:
            head += f", page {p['page']}"
        blocks.append(f"{head}\n{p['text']}")
    return "Passages:\n\n" + "\n\n".join(blocks) + f"\n\nQuestion: {question}"


def _generate(model, body):
    location = current_app.config.get("NMBGMR_ASK_LOCATION", "global")
    host = "aiplatform.googleapis.com" if location == "global" else f"{location}-aiplatform.googleapis.com"
    url = (f"https://{host}/v1/projects/{_project()}/locations/{location}"
           f"/publishers/google/models/{model}:generateContent")
    return requests.post(url, json=body, timeout=60, headers={"Authorization": f"Bearer {_access_token()}"})


def _thinking(model, quick):
    """Keep "thinking" short: answers come from passages we hand over, and the search plan
    is a small JSON. Gemini 3 takes a thinking level, 2.5 a token budget."""
    if model.startswith("gemini-3"):
        return {"thinkingLevel": "low"}
    if model.startswith("gemini-2.5"):
        return {"thinkingBudget": 0 if quick and "flash" in model else 512}
    return None


def _call(system, text, temperature=0.2, json_out=False):
    """One generateContent call, trying the configured models in order. Returns
    (model, text, usage)."""
    base = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": text}]}],
        "generationConfig": {"temperature": temperature, "maxOutputTokens": 4096,
                             **({"responseMimeType": "application/json"} if json_out else {})},
    }
    models = current_app.config.get("NMBGMR_ASK_MODELS") or DEFAULT_MODELS
    if isinstance(models, str):
        models = [m.strip() for m in models.split(",") if m.strip()]
    if _state["model"] in models:  # the one that worked last time first
        models = [_state["model"]] + [m for m in models if m != _state["model"]]
    last = None
    for model in models:
        body = json.loads(json.dumps(base))
        thinking = None if _state.get("no_thinking_config") else _thinking(model, quick=json_out)
        if thinking:
            body["generationConfig"]["thinkingConfig"] = thinking
        r = _generate(model, body)
        if thinking and r.status_code == 400 and "think" in r.text.lower():
            # This model doesn't take that setting: ask without it from now on.
            log.info("nmbgmr ask: %s rejected thinkingConfig %s", model, thinking)
            _state["no_thinking_config"] = True
            del body["generationConfig"]["thinkingConfig"]
            r = _generate(model, body)
        if r.status_code in (400, 404) and "not found" in r.text.lower() or r.status_code == 404:
            log.info("nmbgmr ask: model %s not available (%s)", model, r.status_code)
            last = f"{model}: {r.status_code}"
            continue
        if r.status_code == 403:
            raise AskError("this site isn't allowed to use Vertex AI yet (403)", 503)
        if r.status_code == 429:
            raise AskError("the AI service is busy; try again in a minute", 503)
        if not r.ok:
            raise AskError(f"the AI service failed ({r.status_code}): {r.text[:300]}")
        _state["model"] = model
        d = r.json()
        cand = (d.get("candidates") or [{}])[0]
        out = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", [])
                      if not p.get("thought"))
        if not out.strip():
            raise AskError(f"no answer (finish reason: {cand.get('finishReason', 'unknown')})")
        return model, out.strip(), d.get("usageMetadata") or {}
    raise AskError(f"none of the configured Gemini models is available to this project ({last})", 503)


def gemini(question, passages):
    return _call(SYSTEM, _prompt(question, passages))


PLAN = """You turn questions about New Mexico geology, water and mineral resources into a search of the NMBGMR publications library (titles, abstracts and the full text of reports and maps).

Reply with JSON only: {"required": [...], "concepts": [...]}
- "required": specific names the publications must mention, exactly as they'd be written: places (towns, counties as "X County", basins, mountains, quadrangles, mining districts) and named geologic units ("Abo Formation", "Santa Fe Group"). At most 3. Empty if the question names none.
- "concepts": 3 to 8 short search phrases for what is asked, using the words geologists write in reports, with synonyms: e.g. "how deep is the water" -> "depth to water", "water level", "water table", "groundwater". No generic words like "information" or "New Mexico".
"""


def plan_search(question):
    """{"required": [...], "concepts": [...]} from Gemini, or None."""
    try:
        _, out, _ = _call(PLAN, question, temperature=0, json_out=True)
        d = json.loads(out[out.find("{"): out.rfind("}") + 1])
    except Exception as e:  # noqa: BLE001 - the plain word search still works
        log.warning("nmbgmr ask: search plan failed: %s", str(e)[:300])
        return None
    clean = lambda xs, n: [str(x).strip()[:80] for x in (xs or []) if str(x).strip()][:n]  # noqa: E731
    plan = {"required": clean(d.get("required"), 3), "concepts": clean(d.get("concepts"), 8)}
    return plan if plan["required"] or plan["concepts"] else None


# ---------------------------------------------------------------------------- limits


def _count(key, ttl):
    """Increment a counter in the cache (Redis); returns the new value."""
    try:
        n = (current_cache.get(key) or 0) + 1
        current_cache.set(key, n, timeout=ttl)
        return n
    except Exception:  # noqa: BLE001 - no cache: no limit rather than no answers
        return 1


def _over_limit():
    day = datetime.date.today().isoformat()
    hour = datetime.datetime.now().strftime("%Y%m%d%H")
    if _count(f"nmbgmr-ask:user:{current_user.get_id()}:{hour}", 3700) > int(
            current_app.config.get("NMBGMR_ASK_HOURLY_LIMIT", 30)):
        return "You've asked a lot of questions this hour; please try again later."
    if _count(f"nmbgmr-ask:day:{day}", 90000) > int(current_app.config.get("NMBGMR_ASK_DAILY_LIMIT", 500)):
        return "The library has answered its limit of questions for today; please try again tomorrow."
    return None


# ---------------------------------------------------------------------------- usage

ASKED_KEY = "nmbgmr-ask:asked:{day}"  # questions asked that day (kept ~13 months)
RECENT_KEY = "nmbgmr-ask:recent"      # the latest questions, for the usage dashboard
RECENT_MAX, RECENT_DAYS = 200, 30


def _remember(question):
    """Count the question for the usage dashboard (usage.py) and keep it in a short list of
    recent questions: text and time only, no user, kept 30 days like the logs (the privacy
    policy says so)."""
    now = datetime.datetime.now(datetime.timezone.utc)
    _count(ASKED_KEY.format(day=now.date().isoformat()), 400 * 86400)
    try:
        cutoff = (now - datetime.timedelta(days=RECENT_DAYS)).isoformat()
        recent = [r for r in (current_cache.get(RECENT_KEY) or []) if r.get("t", "") >= cutoff]
        current_cache.set(RECENT_KEY, [{"t": now.isoformat(timespec="minutes"), "q": question}, *recent][:RECENT_MAX],
                          timeout=RECENT_DAYS * 86400)
    except Exception:  # noqa: BLE001 - statistics never stop an answer
        pass


def asked_per_day(days):
    """[(date, questions)] for the last `days` days, oldest first."""
    today = datetime.datetime.now(datetime.timezone.utc).date()
    out = []
    for i in range(days - 1, -1, -1):
        d = today - datetime.timedelta(days=i)
        try:
            n = int(current_cache.get(ASKED_KEY.format(day=d.isoformat())) or 0)
        except Exception:  # noqa: BLE001
            n = 0
        out.append((d, n))
    return out


def recent_questions():
    try:
        return current_cache.get(RECENT_KEY) or []
    except Exception:  # noqa: BLE001
        return []


# ---------------------------------------------------------------------------- views


def ask_api():
    if not enabled():
        return jsonify({"status": 404, "message": "Ask is not enabled on this site"}), 404
    if not current_user.is_authenticated:
        return jsonify({"status": 401, "message": "Log in to use Ask the library."}), 401
    question = " ".join(str((request.get_json(silent=True) or {}).get("question") or "").split())
    if len(question) < 5:
        return jsonify({"status": 400, "message": "Ask a question (a few words at least)."}), 400
    question = question[:MAX_QUESTION]
    limited = _over_limit()
    if limited:
        return jsonify({"status": 429, "message": limited}), 429
    _remember(question)
    started = time.monotonic()
    plan = plan_search(question)
    planned = time.monotonic()
    try:
        passages = retrieve(question, plan) if plan else []
        if len({p["id"] for p in passages}) < 3:
            # The plan's names matched too little (or no plan): the question's own words.
            extra = [p for p in retrieve(question) if p["id"] not in {q["id"] for q in passages}]
            passages = passages + extra
            for i, p in enumerate(passages, 1):
                p["n"] = i
    except Exception as e:  # noqa: BLE001
        log.exception("nmbgmr ask: search failed: %s | q=%r", _search_error(e), question)
        return jsonify({"status": 502, "message": "Couldn't search the library just now; please try again."}), 502
    passages = passages[:TOP_RECORDS * PASSAGES_PER_RECORD]
    searched = time.monotonic()
    if not passages:
        return jsonify({"answer": "", "sources": [], "model": None,
                        "message": "Nothing in the repository matched that question. Try other words."})
    try:
        model, answer, usage = gemini(question, passages)
    except AskError as e:
        log.warning("nmbgmr ask failed: %s | q=%r", e, question)
        return jsonify({"status": e.status, "message": f"Couldn't get an answer: {e}", "sources": passages}), e.status
    # [3], [1][4] and [2, 3]
    cited = sorted({int(n) for group in re.findall(r"\[(\d+(?:\s*,\s*\d+)*)\]", answer)
                    for n in re.split(r"\s*,\s*", group) if 0 < int(n) <= len(passages)})
    log.info(
        "nmbgmr ask: model=%s secs=%.1f (plan %.1f, search %.1f, answer %.1f) passages=%d cited=%s tokens_in=%s tokens_out=%s plan=%s q=%r",
        model, time.monotonic() - started, planned - started, searched - planned, time.monotonic() - searched,
        len(passages), cited,
        usage.get("promptTokenCount"), usage.get("candidatesTokenCount"), plan, question)
    return jsonify({"answer": answer, "sources": passages, "cited": cited, "model": model})


def ask_page():
    if enabled() and not current_user.is_authenticated:
        # Back to /ask (with its ?q=) after logging in.
        return redirect(url_for("security.login", next=request.full_path.rstrip("?")))
    return render_template("nmbgmr_site/ask.html", enabled=enabled())
