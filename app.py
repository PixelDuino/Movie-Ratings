"""Movie Ratings - web version (Streamlit).
Anyone with the link can view, add movies, change ratings and manage people.
Data lives in movie_data.json inside a separate private GitHub repo, so it survives restarts.
Posters and movie details come from TMDB (themoviedb.org).
"""
import base64
import html
import json
import uuid
from datetime import datetime

import requests
import streamlit as st

MIN_PERSON = 2  # movies a director or actor needs to appear in before they can win a stat
MIN_RATED = 5  # movies a person needs to have rated before they can win the Generous / Harshest Critic stats
URL = f"https://api.github.com/repos/{st.secrets['DATA_REPO']}/contents/movie_data.json"
HEAD = {"Authorization": f"Bearer {st.secrets['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json"}
TMDB_KEY = st.secrets.get("TMDB_API_KEY", "")
TMDB = "https://api.themoviedb.org/3"
IMG = "https://image.tmdb.org/t/p/"
DEMONYMS = {"US": "American", "KR": "Korean", "JP": "Japanese", "CN": "Chinese", "HK": "Chinese", "TW": "Taiwanese",
            "TH": "Thai", "AU": "Australian", "GB": "British", "FR": "French", "DE": "German", "ES": "Spanish",
            "IT": "Italian", "CA": "Canadian", "IN": "Indian", "MX": "Mexican", "SE": "Swedish", "DK": "Danish",
            "NO": "Norwegian", "FI": "Finnish", "RU": "Russian", "BR": "Brazilian", "NZ": "New Zealander",
            "IE": "Irish", "ID": "Indonesian", "PH": "Filipino", "VN": "Vietnamese", "SG": "Singaporean",
            "AR": "Argentine", "PL": "Polish", "BE": "Belgian", "NL": "Dutch", "TR": "Turkish", "IR": "Iranian",
            "ZA": "South African", "IS": "Icelandic", "AT": "Austrian", "CH": "Swiss", "CZ": "Czech", "HU": "Hungarian"}
SORTS = ["Top Rated", "Lowest Rated", "Newest Added", "Oldest Added", "A-Z"]


# ---------- storage ----------
@st.cache_data(ttl=30, show_spinner=False)  # keep a copy for 30 seconds so tapping around is instant
def load():
    r = requests.get(URL, headers=HEAD, timeout=15)
    if r.status_code == 404:  # file doesn't exist yet
        return {"raters": {}, "movies": []}, None
    r.raise_for_status()
    j = r.json()
    return json.loads(base64.b64decode(j["content"])), j["sha"]


def save(data, sha, msg):
    body = {"message": msg, "content": base64.b64encode(json.dumps(data, indent=2).encode()).decode()}
    if sha:
        body["sha"] = sha
    r = requests.put(URL, headers=HEAD, json=body, timeout=15)
    if r.status_code in (409, 422):  # the saved file changed since this page loaded it: don't overwrite it
        load.clear()
        st.session_state.flash_err = ("Someone else saved a change a moment ago, so yours was not applied. "
                                      "The latest data has been loaded. Please check it and try again.")
        st.rerun()
    r.raise_for_status()
    load.clear()  # the next page load fetches the fresh version


# ---------- movie database (TMDB) ----------
def tmdb_get(path, **params):
    headers = {"accept": "application/json"}
    if len(TMDB_KEY) > 40:  # the long "Read Access Token"
        headers["Authorization"] = f"Bearer {TMDB_KEY}"
    else:  # the short "API Key"
        params["api_key"] = TMDB_KEY
    r = requests.get(f"{TMDB}{path}", params=params, headers=headers, timeout=10)
    r.raise_for_status()
    return r.json()


@st.cache_data(ttl=3600, show_spinner=False)
def tmdb_search(query, year=None):
    params = dict(query=query, include_adult="false", language="en-US", page=1)
    if year:
        params["year"] = year
    return tmdb_get("/search/movie", **params).get("results", [])[:8]


@st.cache_data(ttl=86400, show_spinner=False)
def tmdb_details(tmdb_id):
    return tmdb_get(f"/movie/{tmdb_id}", language="en-US", append_to_response="credits")


def year_of(r):
    d = (r.get("release_date") or "")[:4]
    return int(d) if d.isdigit() else None


def country_of(details):
    """'Korean', 'American'... from a TMDB details record (the first listed country of origin)."""
    codes = details.get("origin_country") or [c["iso_3166_1"] for c in details.get("production_countries", [])]
    if not codes:
        return None
    names = {c["iso_3166_1"]: c["name"] for c in details.get("production_countries", [])}
    return DEMONYMS.get(codes[0], names.get(codes[0], codes[0]))


def info_from(d):
    """What we keep from a TMDB details record: length, genres, the public score, directors and the top-billed cast."""
    credits = d.get("credits", {})
    cast = sorted(credits.get("cast", []), key=lambda c: c.get("order", 99))
    return {"runtime": d.get("runtime") or None, "genres": [g["name"] for g in d.get("genres", [])],
            "crowd": round(d["vote_average"], 1) if d.get("vote_count", 0) >= 20 and d.get("vote_average") else None,
            "directors": [c["name"] for c in credits.get("crew", []) if c.get("job") == "Director"][:2],
            "cast": [c["name"] for c in cast[:5]]}


def fmt_runtime(mins):
    mins = int(mins)
    return f"{mins // 60}h {mins % 60:02d}m" if mins >= 60 else f"{mins}m"


def poster_img(m, w=64):
    h = round(w * 1.5)
    if m.get("poster"):
        return (f'<img src="{IMG}w154{m["poster"]}" loading="lazy" style="width:{w}px;height:{h}px;object-fit:cover;'
                'border-radius:4px;display:block;">')
    return (f'<div style="width:{w}px;height:{h}px;border-radius:4px;background:rgba(128,128,128,0.18);display:flex;'
            'align-items:center;justify-content:center;opacity:0.6;font-size:0.7rem;text-align:center;">No poster</div>')


def show_poster(m, w=70):
    """A poster for a movie or search result, using Streamlit's own image so it also works inside columns."""
    path = m.get("poster") or m.get("poster_path")
    if path:
        st.image(f"{IMG}w185{path}", width=w)
    else:
        st.markdown('<div style="opacity:0.6;font-size:0.8rem;">No poster</div>', unsafe_allow_html=True)


# ---------- helpers ----------
def pick(container, label, options, **kw):
    """A dropdown you can only tap, not type into, so no phone keyboard pops up."""
    try:
        return container.selectbox(label, options, filter_mode=None, **kw)
    except TypeError:  # very old Streamlit without filter_mode
        return container.selectbox(label, options, **kw)


def wide_button(container, label, **kw):
    try:
        return container.button(label, width="stretch", **kw)
    except TypeError:
        return container.button(label, use_container_width=True, **kw)


def form_btn(container, label):
    try:
        return container.form_submit_button(label, width="stretch")
    except TypeError:
        return container.form_submit_button(label, use_container_width=True)


def set_score(slot, n):
    st.session_state[slot] = n


def tap(label, key, selected, on_click, args):
    kw = dict(key=key, type="primary" if selected else "secondary", on_click=on_click, args=args)
    try:
        return st.button(label, width="stretch", **kw)
    except TypeError:  # older Streamlit versions
        return st.button(label, use_container_width=True, **kw)


def button_grid(grid_key, cells, cols=4):
    """Tappable boxes in a grid. Always the same number of columns (even on a phone) and rows are added as needed.
    cells = [(label, button_key, selected, on_click, args), ...]"""
    with st.container(key=grid_key):
        for i in range(0, len(cells), cols):
            for col, cell in zip(st.columns(cols), cells[i:i + cols]):
                with col:
                    tap(*cell)


def counted(m):
    """The ratings that count towards averages: members only, unless guest ratings are switched on."""
    return {p: v for p, v in m["ratings"].items() if guests_on or not raters.get(p, {}).get("guest")}


def avg_of(m):
    v = list(counted(m).values())
    return sum(v) / len(v) if v else None


def label_of(m):
    return m["title"] + (f" ({m['year']})" if m.get("year") else "")


def country_options():
    return ["Unknown"] + sorted(set(DEMONYMS.values()) | {m.get("country") for m in movies if m.get("country")})


def country_table():
    """[(country, number of movies, average rating, [(movie, average), ...])], best average first."""
    d = {}
    for m in movies:
        a = avg_of(m)
        if a is not None:
            d.setdefault(m.get("country") or "Unknown", []).append((label_of(m), a))
    return sorted(((c, len(v), sum(x[1] for x in v) / len(v), sorted(v, key=lambda x: -x[1])) for c, v in d.items()),
                  key=lambda x: (-x[2], -x[1], x[0]))


def movies_html(rows):
    """One row per movie: poster on the left, title and details in the middle, the average on the right."""
    out = []
    for rank, m in rows:
        a = avg_of(m)
        chips = "".join(
            f'<span style="margin-right:12px;white-space:nowrap;{"opacity:0.5;" if raters.get(p, {}).get("guest") else ""}">'
            f'<span style="opacity:0.65;">{html.escape(p)}</span> <b>{v}</b></span>'
            for p, v in m["ratings"].items())
        sub = " | ".join(x for x in (str(m["year"]) if m.get("year") else "", m.get("country") or "",
                                     fmt_runtime(m["runtime"]) if m.get("runtime") else "",
                                     f"Dir. {m['directors'][0]}" if m.get("directors") else "") if x)
        if m.get("crowd"):
            chips += f'<span style="white-space:nowrap;opacity:0.65;">TMDB <b>{m["crowd"]}</b></span>'
        out.append(
            '<div style="display:flex;gap:12px;align-items:flex-start;border-top:1px solid rgba(128,128,128,0.25);padding:12px 4px;">'
            f'<div style="flex:none;">{poster_img(m)}</div><div style="flex:1;min-width:0;">'
            '<div style="display:flex;justify-content:space-between;align-items:baseline;gap:12px;">'
            f'<div style="font-weight:700;font-size:1.15rem;">{f"{rank}. " if rank else ""}{html.escape(m["title"])}</div>'
            f'<div style="font-weight:700;font-size:1.4rem;color:#2a9d8f;white-space:nowrap;">{"-" if a is None else f"{a:.1f}"}</div></div>'
            f'<div style="opacity:0.65;font-size:0.9rem;">{html.escape(sub)}</div>'
            f'<div style="margin-top:6px;font-size:0.95rem;">{chips}</div></div></div>')
    return "".join(out)


ARROW_CSS = ("<style>.aw summary{display:block;list-style:none;cursor:pointer;}"
             ".aw summary::-webkit-details-marker{display:none;}"
             ".aw .arrow{display:inline-block;width:7px;height:7px;margin:0 4px 3px 0;border-right:2px solid currentColor;"
             "border-bottom:2px solid currentColor;transform:rotate(45deg);opacity:0.6;}"
             ".aw[open] .arrow{transform:rotate(-135deg);margin-bottom:-2px;}</style>")
ordinal = lambda n: {1: "1st", 2: "2nd", 3: "3rd"}.get(n, f"{n}th")
PODIUM_MEDAL = ["#d4af37", "#aab0b8", "#cd7f32"]  # gold, silver, bronze: the thin line on top of each step


def podium_html(top):
    """The top three as a podium: 2nd on the left, 1st in the middle (tallest), 3rd on the right.
    top: up to three rows of (name, shown value, rank)."""
    if not top:
        return ""
    heights, cells = [118, 92, 72], []
    for pos in (1, 0, 2):
        if pos >= len(top):
            cells.append('<div style="flex:1;"></div>')
            continue
        name, shown, rank = top[pos]
        cells.append(
            f'<div style="flex:1;min-width:0;min-height:{heights[pos]}px;box-sizing:border-box;padding:10px 6px;text-align:center;'
            f'background:rgba(128,128,128,0.10);border-top:3px solid {PODIUM_MEDAL[pos]};border-radius:4px 4px 0 0;">'
            f'<div style="font-size:0.8rem;opacity:0.6;">{ordinal(rank)}</div>'
            f'<div style="font-weight:700;font-size:1.0rem;word-break:break-word;">{html.escape(name)}</div>'
            f'<div style="font-weight:700;color:#2a9d8f;white-space:nowrap;">{html.escape(shown)}</div></div>')
    return '<div style="display:flex;align-items:flex-end;gap:6px;padding:10px 0 6px 0;">' + "".join(cells) + "</div>"


def ranked(items, high=True):
    """[(name, value)] -> [(name, value, rank)], best first, ties share a rank."""
    items = sorted(items, key=lambda x: (-x[1] if high else x[1], x[0]))
    out, prev, rank = [], None, 0
    for i, (n, v) in enumerate(items, 1):
        if round(v, 2) != prev:
            rank, prev = i, round(v, 2)
        out.append((n, v, rank))
    return out


def stat_cards():
    """A list of section names (text) and cards: (title, description, [(name, shown value, rank), ...])."""
    avgs = [(label_of(m), avg_of(m)) for m in movies if avg_of(m) is not None]
    gaps = [(label_of(m), max(c.values()) - min(c.values())) for m in movies for c in [counted(m)] if len(c) >= 2]
    people = [p for p in raters if guests_on or not raters[p].get("guest")]
    per = {p: [m["ratings"][p] for m in movies if p in m["ratings"]] for p in people}
    means = [(p, sum(v) / len(v)) for p, v in per.items() if len(v) >= MIN_RATED]
    ctry = [(c, a) for c, n, a, _ in country_table()]

    def by(keys_of, min_n=1):
        d = {}
        for m in movies:
            if avg_of(m) is not None:
                for k in keys_of(m):
                    d.setdefault(k, []).append(avg_of(m))
        return {k: v for k, v in d.items() if len(v) >= min_n}
    mean = lambda v: sum(v) / len(v)
    genres, directors, actors = by(lambda m: m.get("genres") or []), by(lambda m: m.get("directors") or [], MIN_PERSON), by(lambda m: m.get("cast") or [], MIN_PERSON)
    crowd = [(label_of(m), avg_of(m) - m["crowd"]) for m in movies if m.get("crowd") and avg_of(m) is not None]
    off = {p: [abs(m["ratings"][p] - m["crowd"]) for m in movies if p in m["ratings"] and m.get("crowd")] for p in people}
    runs = [(label_of(m), m["runtime"]) for m in movies if m.get("runtime")]
    hours = [(p, sum(m["runtime"] for m in movies if p in m["ratings"] and m.get("runtime"))) for p in people]
    f1 = lambda v: f"{v:.1f}"
    show = lambda rows, fmt: [(n, fmt(v), r) for n, v, r in rows]
    with_n = lambda d: (lambda n, v: f"{v:.1f} ({len(d[n])})")  # average and how many movies it is based on
    show2 = lambda rows, fmt: [(n, fmt(n, v), r) for n, v, r in rows]
    vs = lambda v: f"{v:+.1f} vs TMDB"
    return [
        "Ratings",
        ("Top Rated Movie", "The highest average rating.", show(ranked(avgs), f1)),
        ("Wooden Spoon", "The lowest average rating.", show(ranked(avgs, high=False), f1)),
        ("Most Divisive", "The biggest gap between the highest and lowest rating a movie got.",
         show(ranked([g for g in gaps if g[1] > 0]), lambda v: f"{v:.0f} points apart")),
        ("Harshest Critic", f"The lowest average rating given (at least {MIN_RATED} movies).", show(ranked(means, high=False), f1)),
        "Against The Crowd",
        ("Hidden Gem", "Rated higher than TMDB's public score, by the most.", show(ranked([g for g in crowd if g[1] > 0]), vs)),
        ("Overrated", "Rated lower than TMDB's public score, by the most.", show(ranked([g for g in crowd if g[1] < 0], high=False), vs)),
        ("Biggest Contrarian", f"The ratings furthest from the public score, on average (at least {MIN_RATED} movies).",
         show(ranked([(p, mean(v)) for p, v in off.items() if len(v) >= MIN_RATED]), lambda v: f"{v:.1f} away")),
        "Where From",
        ("Best Country", "The highest average rating by country of origin.", show(ranked(ctry), f1)),
        ("Best Genre", "The highest average rating by genre (the number of movies is in brackets).",
         show2(ranked([(g, mean(v)) for g, v in genres.items()]), with_n(genres))),
        "Directors And Actors",
        ("Best Director", f"The highest average rating (at least {MIN_PERSON} movies).",
         show2(ranked([(d, mean(v)) for d, v in directors.items()]), with_n(directors))),
        ("Favourite Actor", f"The highest average rating of the movies they are in (at least {MIN_PERSON} movies).",
         show2(ranked([(a, mean(v)) for a, v in actors.items()]), with_n(actors))),
        ("Most Seen Actor", "In the most movies we have watched.",
         show(ranked([(a, len(v)) for a, v in actors.items()]), lambda v: f"{v:.0f} movies")),
        "Runtime",
        ("Longest Movie", "The longest running time.", show(ranked(runs), fmt_runtime)),
        ("Shortest Movie", "The shortest running time.", show(ranked(runs, high=False), fmt_runtime)),
        ("Most Hours Watched", "The most time spent watching the movies they rated.",
         show(ranked([h for h in hours if h[1] > 0]), fmt_runtime)),
    ]


def stats_html(cards):
    """Each stat is a card. Tap it to open: a podium for the top three, everyone else listed underneath."""
    out = [ARROW_CSS]
    for card in cards:
        if isinstance(card, str):  # a section heading
            out.append(f'<div style="margin-top:26px;font-size:0.8rem;font-weight:700;letter-spacing:0.08em;opacity:0.55;'
                       f'text-transform:uppercase;">{html.escape(card)}</div>')
            continue
        title, desc, rows = card
        box = "border-top:1px solid rgba(128,128,128,0.25);padding:12px 4px;"
        head = ('<div style="display:flex;justify-content:space-between;align-items:center;">'
                f'<div style="font-weight:700;font-size:1.15rem;">{html.escape(title)}</div>'
                f'{"<span class=arrow></span>" if rows else ""}</div>'
                f'<div style="opacity:0.65;font-size:0.85rem;">{html.escape(desc)}</div>')
        if not rows:
            out.append(f'<div style="{box}">{head}<div style="opacity:0.55;padding-top:6px;">Nothing yet.</div></div>')
            continue
        more = "".join(
            '<div style="display:flex;justify-content:space-between;align-items:baseline;gap:12px;padding:8px 0 0 12px;">'
            f'<div style="font-size:1.05rem;"><span style="display:inline-block;min-width:2.8em;opacity:0.6;">{ordinal(r)}</span>'
            f'{html.escape(n)}</div><div style="font-size:1rem;color:#2a9d8f;white-space:nowrap;">{html.escape(s)}</div></div>'
            for n, s, r in rows[3:])
        out.append(f'<details class="aw" style="{box}"><summary>{head}</summary>{podium_html(rows[:3])}{more}</details>')
    st.markdown("".join(out), unsafe_allow_html=True)


def apply_tmdb(m, r, with_country=False):
    """Attach a TMDB search result (poster, id, year) to one of our movies."""
    m["tmdb_id"], m["poster"] = r["id"], r.get("poster_path")
    if year_of(r):
        m["year"] = year_of(r)
    try:
        d = tmdb_details(r["id"])
        m.update(info_from(d))
        if with_country:
            m["country"] = country_of(d) or m.get("country")
    except requests.RequestException:
        pass


def auto_match():
    """Give every movie without a poster the top TMDB search result for its title (and year, when we have one)."""
    done = 0
    for m in movies:
        if m.get("poster"):
            continue
        try:
            res = (tmdb_search(m["title"], m.get("year")) if m.get("year") else []) or tmdb_search(m["title"])
        except requests.RequestException:
            continue
        if res and res[0].get("poster_path"):
            apply_tmdb(m, res[0])
            done += 1
    return done


def fill_info():
    """Fetch length, genres, public score, directors and cast for every matched movie that doesn't have them yet."""
    done = 0
    for m in movies:
        if m.get("tmdb_id") and "crowd" not in m:
            try:
                m.update(info_from(tmdb_details(m["tmdb_id"])))
                done += 1
            except requests.RequestException:
                continue
    return done


def admin_tools():
    """Add and manage people. Lives in the side panel (the small arrow at the top left)."""
    if "side_flash" in st.session_state:
        st.success(st.session_state.pop("side_flash"))
    with st.form("add", clear_on_submit=True):
        name = st.text_input("New Person")
        guest = st.checkbox("Guest (Not Counted In Averages)")
        if st.form_submit_button("Add Person") and name.strip():
            name = name.strip()
            if name.lower() in [p.lower() for p in raters]:
                st.error("That person already exists.")
            else:
                raters[name] = {"guest": guest}
                save(data, sha, f"Add person {name}")
                st.session_state.side_flash = f"Added {name}"
                st.rerun()

    if raters:
        st.divider()
        st.subheader("Manage People")
        who = pick(st, "Person", list(raters), key="manage_who")
        with st.form("rename", clear_on_submit=True):
            new = st.text_input("New Name")
            if st.form_submit_button("Rename Person"):
                new = new.strip()
                if not new:
                    st.error("Enter a new name.")
                elif new == who:
                    st.error("That is already their name.")
                elif new.lower() in [p.lower() for p in raters if p != who]:
                    st.error("Another person already has that name.")
                else:
                    data["raters"] = {(new if k == who else k): v for k, v in raters.items()}
                    for m in movies:
                        m["ratings"] = {(new if k == who else k): v for k, v in m["ratings"].items()}
                    save(data, sha, f"Rename {who} to {new}")
                    st.session_state.side_flash = f"Renamed {who} to {new}. All their ratings were updated."
                    st.rerun()
        is_guest = raters[who].get("guest", False)
        if st.button("Make Member" if is_guest else "Make Guest", key="guest_toggle"):
            raters[who]["guest"] = not is_guest
            save(data, sha, f"{who} is now a {'member' if is_guest else 'guest'}")
            st.session_state.side_flash = f"{who} is now a {'member' if is_guest else 'guest'}."
            st.rerun()
        rated = sum(who in m["ratings"] for m in movies)
        if rated:
            st.caption(f"{who} has rated {rated} movie{'' if rated == 1 else 's'}, so can't be removed.")
        elif st.checkbox(f"I Want To Remove {who}", key=f"rm_ok_{who}") and st.button("Remove Person"):
            del raters[who]
            save(data, sha, f"Remove person {who}")
            st.session_state.side_flash = f"Removed {who}."
            st.rerun()


# ---------- add a movie ----------
def choose_movie(r):
    st.session_state.add_pick = {"tmdb_id": r.get("id"), "title": r["title"], "year": year_of(r), "poster": r.get("poster_path")}
    st.session_state.add_who = []
    for k in [k for k in st.session_state if str(k).startswith("add_r_")]:
        del st.session_state[k]


def reset_add():
    st.session_state.add_pick = None
    st.session_state.add_who = []


def toggle_who(name):
    who = st.session_state.get("add_who", [])
    st.session_state.add_who = [p for p in who if p != name] if name in who else who + [name]


def search_results(query, key, on_pick, limit=6):
    """Poster + title + year for each search hit, with a button to pick it."""
    try:
        results = tmdb_search(query)
    except requests.RequestException:
        st.error("Couldn't reach the movie database. Try again in a moment.")
        return
    if not results:
        st.info("No movies found. Try another spelling.")
    for r in results[:limit]:
        with st.container(key=f"grid_{key}_{r['id']}"):
            c1, c2 = st.columns([1, 3])
            with c1:
                show_poster(r)
            with c2:
                st.markdown(f"**{r['title']}**" + (f" ({year_of(r)})" if year_of(r) else ""))
                if r.get("original_title") and r["original_title"] != r["title"]:
                    st.markdown(f'<span style="opacity:0.65;">{html.escape(r["original_title"])}</span>', unsafe_allow_html=True)
                on_pick(r)


@st.fragment
def add_movie():
    if not TMDB_KEY:
        st.warning("Poster search is off. Add TMDB_API_KEY to the app's secrets to turn it on.")
    chosen = st.session_state.get("add_pick")
    if not chosen:
        q = st.text_input("Search For A Movie", key="add_q")
        if len(q.strip()) >= 2 and TMDB_KEY:
            search_results(q.strip(), "add",
                           lambda r: st.button("Select", key=f"sel_{r['id']}", on_click=choose_movie, args=(r,)))
        with st.expander("Can't Find It? Add It By Hand"):
            with st.form("manual", clear_on_submit=True):
                t = st.text_input("Title")
                y = st.number_input("Year (0 If Unknown)", 0, 2100, 0)
                if form_btn(st, "Use This Movie") and t.strip():
                    st.session_state.add_pick = {"tmdb_id": None, "title": t.strip(), "year": int(y) or None, "poster": None}
                    st.session_state.add_who = []
                    st.rerun(scope="fragment")
        return

    details = None
    if chosen.get("tmdb_id") and TMDB_KEY:
        try:
            details = tmdb_details(chosen["tmdb_id"])
        except requests.RequestException:
            pass
    c1, c2 = st.columns([1, 3])
    with c1:
        show_poster(chosen)
    with c2:
        st.markdown(f"### {chosen['title']}" + (f" ({chosen['year']})" if chosen["year"] else ""))
        st.button("Pick A Different Movie", key="add_reset", on_click=reset_add)
        if chosen.get("watch_id") and st.button("Remove From Watchlist", key="add_unwatch"):
            watchlist[:] = [w for w in watchlist if w["id"] != chosen["watch_id"]]
            save(data, sha, f"Remove {chosen['title']} from the watchlist")
            reset_add()
            st.session_state.flash = f"Removed {chosen['title']} from the watchlist."
            st.rerun()
    dup = next((m for m in movies if (chosen["tmdb_id"] and m.get("tmdb_id") == chosen["tmdb_id"])
                or (m["title"].lower() == chosen["title"].lower() and m.get("year") == chosen["year"])), None)
    if dup:
        st.warning(f"{label_of(dup)} is already in the list. You can change its ratings in Edit Movie.")
    options = country_options()
    guess = chosen.get("country") or (country_of(details) if details else None)
    country = st.selectbox("Country", options, index=options.index(guess) if guess in options else 0,
                           key=f"add_country_{chosen['tmdb_id'] or chosen['title']}")
    st.markdown("**Who Watched**")
    who = [p for p in st.session_state.get("add_who", []) if p in raters]
    button_grid("grid_who", [(p, f"aw_{i}", p in who, toggle_who, (p,)) for i, p in enumerate(raters)])
    for i, p in enumerate(raters):
        if p in who:
            st.markdown(f"**{p}'s Rating**")
            cur = st.session_state.get(f"add_r_{p}")
            button_grid(f"grid_rate{i}", [(str(n), f"ar_{i}_{n}", cur == n, set_score, (f"add_r_{p}", n)) for n in range(1, 11)], cols=5)
    ratings = {p: st.session_state.get(f"add_r_{p}") for p in who}
    if wide_button(st, "Add Movie", key="add_save", type="primary"):
        if dup:
            st.error("That movie is already in the list.")
        elif not who:
            st.error("Tap at least one person who watched it.")
        elif any(v is None for v in ratings.values()):
            st.error("Tap a rating for everyone you picked.")
        else:
            m = {"id": uuid.uuid4().hex[:8], "title": chosen["title"], "year": chosen["year"],
                 "country": None if country == "Unknown" else country, "tmdb_id": chosen["tmdb_id"],
                 "poster": chosen["poster"], "genres": [], "ratings": ratings, "added": datetime.now().strftime("%Y-%m-%d")}
            if details:
                m.update(info_from(details))
            movies.append(m)
            watchlist[:] = [w for w in watchlist if w["id"] != chosen.get("watch_id")
                            and not (m["tmdb_id"] and w.get("tmdb_id") == m["tmdb_id"])]
            save(data, sha, f"Add movie {m['title']}")
            reset_add()
            st.session_state.flash = f"Added {label_of(m)}. Average {avg_of(m):.1f}" if avg_of(m) is not None else f"Added {label_of(m)}."
            st.rerun()


# ---------- watchlist ----------
def watched_it(w):
    """'Watched It': open the Add Movie screen with this movie already chosen, ready for ratings."""
    st.session_state.add_pick = {"tmdb_id": w.get("tmdb_id"), "title": w["title"], "year": w.get("year"),
                                 "poster": w.get("poster"), "country": w.get("country"), "watch_id": w["id"]}
    st.session_state.add_who = []
    for k in [k for k in st.session_state if str(k).startswith("add_r_")]:
        del st.session_state[k]
    st.session_state.page = "Add Movie"


def put_on_watchlist(item, message):
    watchlist.append(item)
    save(data, sha, f"Watchlist: {item['title']}")
    st.session_state.wl_n = st.session_state.get("wl_n", 0) + 1  # a fresh, empty search box
    st.session_state.flash = message
    st.rerun()


@st.fragment
def add_watch():
    n = st.session_state.get("wl_n", 0)
    q = st.text_input("Search For A Movie To Watch", key=f"wl_q_{n}")
    if len(q.strip()) >= 2 and TMDB_KEY:
        def pick_watch(r):
            if any(m.get("tmdb_id") == r["id"] for m in movies):
                st.markdown('<span style="opacity:0.65;">Already rated</span>', unsafe_allow_html=True)
            elif any(w.get("tmdb_id") == r["id"] for w in watchlist):
                st.markdown('<span style="opacity:0.65;">Already on the watchlist</span>', unsafe_allow_html=True)
            elif st.button("Add To Watchlist", key=f"wl_{r['id']}"):
                try:
                    d = tmdb_details(r["id"])
                except requests.RequestException:
                    d = {}
                put_on_watchlist({"id": uuid.uuid4().hex[:8], "title": r["title"], "year": year_of(r), "tmdb_id": r["id"],
                                  "poster": r.get("poster_path"), "country": country_of(d) if d else None,
                                  "genres": [g["name"] for g in d.get("genres", [])],
                                  "added": datetime.now().strftime("%Y-%m-%d")}, f"{r['title']} added to the watchlist.")
        search_results(q.strip(), "wls", pick_watch)
    with st.expander("Can't Find It? Add It By Hand"):
        with st.form("wl_manual", clear_on_submit=True):
            t = st.text_input("Title")
            y = st.number_input("Year (0 If Unknown)", 0, 2100, 0)
            if form_btn(st, "Add To Watchlist") and t.strip():
                put_on_watchlist({"id": uuid.uuid4().hex[:8], "title": t.strip(), "year": int(y) or None, "tmdb_id": None,
                                  "poster": None, "country": None, "genres": [],
                                  "added": datetime.now().strftime("%Y-%m-%d")}, f"{t.strip()} added to the watchlist.")


def watchlist_view():
    """A grid of posters with the names underneath. Tap a poster to rate that movie."""
    if not watchlist:
        st.info("Nothing on the watchlist yet.")
        return
    st.markdown(f"**{len(watchlist)} to watch**")
    css = ['[class*="st-key-wp_"] button{aspect-ratio:2/3;width:100% !important;min-height:0 !important;height:auto !important;'
           'padding:0 !important;background-size:cover !important;background-position:center !important;'
           'background-repeat:no-repeat !important;border:1px solid rgba(128,128,128,0.35) !important;border-radius:6px !important;}'
           '[class*="st-key-wp_"] button:hover{border-color:#ff4b4b !important;}']
    items = list(reversed(watchlist))  # newest first
    with st.container(key="grid_wp"):
        for i in range(0, len(items), 3):
            for col, w in zip(st.columns(3), items[i:i + 3]):
                if w.get("poster"):  # the poster is the button's background; its label is hidden
                    css.append(f'.st-key-wp_{w["id"]} button{{background-image:url("{IMG}w342{w["poster"]}") !important;'
                               f'color:transparent !important;}}.st-key-wp_{w["id"]} button p{{opacity:0;}}')
                wide_button(col, w["title"], key=f"wp_{w['id']}", on_click=watched_it, args=(w,))
                year = f'<br><span style="opacity:0.6;">{w["year"]}</span>' if w.get("year") else ""
                col.markdown(f'<div style="text-align:center;font-size:0.85rem;line-height:1.25;padding:2px 0 14px 0;">'
                             f'{html.escape(w["title"])}{year}</div>', unsafe_allow_html=True)
    st.markdown("<style>" + "".join(css) + "</style>", unsafe_allow_html=True)


# ---------- edit a movie ----------
def edit_movie():
    missing = sum(1 for m in movies if not m.get("poster"))
    if missing and TMDB_KEY:
        if wide_button(st, f"Auto-Match Posters ({missing} Missing)", key="auto"):
            with st.spinner("Looking up posters..."):
                n = auto_match()
            save(data, sha, f"Auto-match {n} posters")
            st.session_state.flash = f"Matched {n} of {missing} posters. Check them, and fix any wrong ones below."
            st.rerun()
    unfilled = sum(1 for m in movies if m.get("tmdb_id") and "crowd" not in m)
    if unfilled and TMDB_KEY:
        if wide_button(st, f"Fill In Movie Info ({unfilled} Missing)", key="fill"):
            with st.spinner("Looking up movie info..."):
                n = fill_info()
            save(data, sha, f"Fill in info for {n} movies")
            st.session_state.flash = f"Filled in the info for {n} of {unfilled} movies."
            st.rerun()
    by_id = {m["id"]: m for m in movies}
    mid = st.selectbox("Movie", list(by_id), format_func=lambda i: label_of(by_id[i]), key="edit_sel")
    m = by_id[mid]
    c1, c2 = st.columns([1, 3])
    with c1:
        show_poster(m)
    with c2:
        st.markdown(f"### {label_of(m)}")
    with st.form(f"edit_{mid}"):
        title = st.text_input("Title", m["title"])
        year = st.number_input("Year (0 If Unknown)", 0, 2100, int(m.get("year") or 0))
        options = country_options()
        country = st.selectbox("Country", options, index=options.index(m["country"]) if m.get("country") in options else 0)
        st.markdown("**Ratings** (0 = didn't watch)")
        new = {p: st.number_input(p, 0, 10, int(m["ratings"].get(p, 0)), key=f"er_{mid}_{i}") for i, p in enumerate(raters)}
        if form_btn(st, "Save Changes"):
            if not title.strip():
                st.error("Enter a title.")
            elif not any(new.values()):
                st.error("A movie needs at least one rating.")
            else:
                m["title"], m["year"] = title.strip(), int(year) or None
                m["country"] = None if country == "Unknown" else country
                m["ratings"] = {p: v for p, v in new.items() if v}
                save(data, sha, f"Edit movie {m['title']}")
                st.session_state.flash = f"Saved {label_of(m)}."
                st.rerun()
    if TMDB_KEY:
        with st.expander("Find The Right Poster"):
            q = st.text_input("Search", value=m["title"], key=f"pq_{mid}")
            both = st.checkbox("Also Update The Country", key=f"pc_{mid}")
            if len(q.strip()) >= 2:
                def use_button(r):
                    if st.button("Use This One", key=f"use_{mid}_{r['id']}"):
                        apply_tmdb(m, r, with_country=both)
                        save(data, sha, f"Poster for {m['title']}")
                        st.session_state.flash = f"Updated {label_of(m)}."
                        st.rerun()
                search_results(q.strip(), f"fix{mid}", use_button, limit=5)
    if st.checkbox("I Want To Delete This Movie", key=f"del_ok_{mid}") and st.button("Delete Movie", key="del_movie"):
        movies.remove(m)
        save(data, sha, f"Delete movie {m['title']}")
        st.session_state.flash = f"Deleted {label_of(m)}."
        st.rerun()


# ---------- page ----------
st.set_page_config(page_title="Movie Ratings", initial_sidebar_state="collapsed")
st.title("Movie Ratings")
data, sha = load()
raters, movies = data.setdefault("raters", {}), data.setdefault("movies", [])
watchlist = data.setdefault("watchlist", [])  # movies to watch later
if "flash_err" in st.session_state:
    st.error(st.session_state.pop("flash_err"))
if "flash" in st.session_state:
    st.success(st.session_state.pop("flash"))

# Streamlit's built-in st.tabs jump back to the first tab on reruns, so these tabs are a keyed radio
# (which remembers the selection) styled with CSS to look like normal tabs.
st.markdown("""
<style>
.st-key-page div[role="radiogroup"] { gap: 0; flex-wrap: wrap; border-bottom: 1px solid rgba(128,128,128,0.35); }
.st-key-page div[role="radiogroup"] label { padding: 8px 14px; margin: 0; cursor: pointer; border-bottom: 2px solid transparent; }
.st-key-page div[role="radiogroup"] label > div:first-child { display: none; }
.st-key-page div[role="radiogroup"] label:has(input:checked) { border-bottom-color: #ff4b4b; }
.st-key-page div[role="radiogroup"] label:has(input:checked) p { color: #ff4b4b; font-weight: 600; }
/* hide the little hover toolbar (download CSV, fullscreen, search) on tables */
[data-testid="stElementToolbar"], [data-testid="stDataFrameToolbar"] { display: none !important; }
/* pull the title up closer to the top bar */
[data-testid="stMainBlockContainer"], .block-container { padding-top: 3.75rem !important; }
[data-testid="stHeading"] h1 { padding-top: 0.25rem !important; }
/* tappable tile grids: columns never stack, even on a phone */
[class*="st-key-grid_"] [data-testid="stHorizontalBlock"] { flex-wrap: nowrap !important; gap: 0.4rem !important; }
[class*="st-key-grid_"] [data-testid="stColumn"], [class*="st-key-grid_"] [data-testid="column"] {
    min-width: 0 !important; flex: 1 1 0 !important; width: auto !important; }
[class*="st-key-grid_"] button { min-height: 2.8rem; padding: 0.25rem 0.2rem; }
[class*="st-key-grid_"] button p { font-size: 0.9rem; line-height: 1.1; overflow-wrap: anywhere; }
[class*="st-key-grid_rate"] button p { font-size: 1.15rem; font-weight: 600; }
[class*="st-key-grid_add_"] [data-testid="stColumn"]:first-child, [class*="st-key-grid_fix"] [data-testid="stColumn"]:first-child,
[class*="st-key-grid_wl"] [data-testid="stColumn"]:first-child {
    flex: 0 0 76px !important; }
</style>
""", unsafe_allow_html=True)

with st.sidebar:
    st.subheader("Settings")
    st.checkbox("Include Guest Ratings", key="guests",
                help="Guests' ratings are always shown, but only count towards averages when this is on.")
    guests_on = bool(st.session_state.get("guests", False))
    st.divider()
    admin_tools()

pages = ["Movies", "Watchlist", "Add Movie", "Edit Movie", "Stats"]
if st.session_state.get("page") not in pages:
    st.session_state.page = "Movies"
page = st.radio("Page", pages, horizontal=True, key="page", label_visibility="collapsed")

# ----- movies -----
if page == "Movies":
    if not movies:
        st.info("No movies yet.")
    else:
        c1, c2 = st.columns(2)
        sort = pick(c1, "Sort", SORTS, key="sort", label_visibility="collapsed")
        countries = sorted({m.get("country") or "Unknown" for m in movies})
        ctry = pick(c2, "Country", ["All Countries"] + countries, key="ctry", label_visibility="collapsed")
        shown = [m for m in movies if ctry == "All Countries" or (m.get("country") or "Unknown") == ctry]
        vals = [avg_of(m) for m in shown if avg_of(m) is not None]
        mins = sum(m.get("runtime") or 0 for m in shown)
        st.markdown(f"**{len(shown)} movies**" + (f" | average {sum(vals) / len(vals):.1f}" if vals else "")
                    + (f" | {fmt_runtime(mins)} watched" if mins else ""))
        rated = lambda m: avg_of(m) if avg_of(m) is not None else -1
        if sort == "Top Rated":
            shown.sort(key=lambda m: (-rated(m), m["title"]))
        elif sort == "Lowest Rated":
            shown.sort(key=lambda m: (rated(m) if avg_of(m) is not None else 99, m["title"]))
        elif sort == "Newest Added":
            shown.reverse()
        elif sort == "A-Z":
            shown.sort(key=lambda m: m["title"].lower())
        numbered = sort in ("Top Rated", "Lowest Rated")
        st.markdown(movies_html([(i if numbered else None, m) for i, m in enumerate(shown, 1)]), unsafe_allow_html=True)
        st.caption("Posters and movie details from TMDB. This app is not endorsed or certified by TMDB.")

# ----- watchlist -----
elif page == "Watchlist":
    add_watch()
    watchlist_view()

# ----- add movie -----
elif page == "Add Movie":
    add_movie()

# ----- edit movie -----
elif page == "Edit Movie":
    if movies:
        edit_movie()
    else:
        st.info("No movies yet.")

# ----- stats -----
else:
    if not movies:
        st.info("No movies yet.")
    else:
        gap = sum(1 for m in movies if m.get("tmdb_id") and "crowd" not in m)
        if gap:
            st.info(f"{gap} movies are missing their details. Press Fill In Movie Info on the Edit Movie tab.")
        stats_html(stat_cards())
