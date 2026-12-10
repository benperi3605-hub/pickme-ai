#!/usr/bin/env python3
"""reddit_email.py: build the "This week on Reddit" client email (newsletter layout) from one JSON file of answer
cards, and refuse to build it when a card breaks the writing rules or the compliance gate.

Why (Ben 2026-11-19): Reddit refuses every machine reader we have (rules since 11-06, search since 11-12, feeds since
11-19, API request rejected), so the weekly run no longer depends on reading Reddit. It writes ANSWER CARDS. A card is
either a named thread a person gave us, or a live-search link the owner opens to pick the newest matching post. The
owner seeing the post is the live check.

    python3 tools/reddit_email.py cards.json --out out_dir      # writes email.html, email.txt, prints the lint result
    python3 tools/reddit_email.py --self-test

cards.json:
  business, name, date_line, short_version, what_asked, why_1, account ("u/Name" or ""), mode ("warm-up"|"mention"),
  forbidden: [business names that must not appear in a warm-up answer],
  setup: [{bold, text}]            optional "Before you start" steps (new account)
  cards: [{kind: "thread"|"search", subreddit, title, url, posted (thread only), note (optional), text: [paragraphs],
           value: one line, why this answer is worth posting (required, Ben 2026-11-20),
           found: "YYYY-MM-DD" (thread only: the day the link reached us), rules: "saved YYYY-MM-DD" or "sitewide"}]
  consolidated: true (a one-off catch-up of past direct links: skips the freshness check; Ben asks for it)
  as_of: "YYYY-MM-DD" (the run date; thread cards older than FRESH_DAYS are refused)

Direct links only (Ben 2026-11-23: "only send me emails with direct links to Reddit postings"): search cards are
refused unless cards.json sets allow_search: true. No fitting direct link -> no email.
Direct links first (Ben 2026-11-20: "prioritize the posts where you can click on it and it takes you right to the
post"). A thread card opens the post itself and must be a /comments/ link found in the last FRESH_DAYS days (older
posts get removed or locked). Thread cards always print before search cards. A search card is the fallback when no
fresh direct link came in, and says so.
  audience: "ben" (default since 2026-11-20: a brief for Ben, "Good morning Ben,", poster named on each card, a
            "Needs you" list, signed by the agent) or "owner" (forward-ready, greeting to the owner)
  poster: who posts, for the Ben brief ("Jeremy, from u/SPAgencyInc")
  score: {now, date, context}      optional; measured numbers only
  todos: [{bold, text}]
"""
import argparse, datetime, html, json, os, re, sys, urllib.parse

BANNED = ["great question", "i hope this helps", "hope this helps", "feel free to reach out", "happy to help", "game-changer",
          "unlock", "leverage", "seamless", "robust", "elevate", "dive in", "in today's world", "navigate the landscape",
          "it's worth noting", "at the end of the day"]
PITCH = [r"\bdm me\b", r"\bmessage me\b", r"\bcontact me\b", r"\bcall (me|us)\b", r"\bcheck (out )?my profile\b", r"https?://", r"www\.",
         r"\(?\b\d{3}\)?[-. ]\d{3}[-. ]\d{4}\b"]
FRESH_DAYS = 2
THREAD_URL = re.compile(r"^https://www\.reddit\.com/r/[A-Za-z0-9_]+/comments/[a-z0-9]+(/[^\s?#]*)?/?$")
EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-⛿✀-➿️]")


def search_url(sub: str, words: str, window: str = "month") -> str:
    """A Reddit search inside one subreddit, newest first. The owner opens it; nothing here fetches it."""
    return f"https://www.reddit.com/r/{sub}/search/?q={urllib.parse.quote_plus(words)}&restrict_sr=1&sort=new&t={window}"


MARK_URL = re.compile(r"^https://pickme-ai\.com/portals/posted/\?t=[a-f0-9]{48}$")


def lint(d: dict) -> list:
    """Every problem that must stop the email. Empty list = clean."""
    bad = []

    def walk(x, where):
        if isinstance(x, str):
            if "—" in x or "–" in x:
                bad.append(f"{where}: long dash")
            if EMOJI.search(x):
                bad.append(f"{where}: emoji")
            if "!" in x and not where.endswith(".url"):
                bad.append(f"{where}: exclamation point")
            low = x.lower()
            for b in BANNED:
                if b in low:
                    bad.append(f"{where}: stock phrase '{b}'")
        elif isinstance(x, list):
            for i, y in enumerate(x):
                walk(y, f"{where}[{i}]")
        elif isinstance(x, dict):
            for k, y in x.items():
                walk(y, f"{where}.{k}")
    walk(d, "email")

    cards = d.get("cards") or []
    if not cards:
        bad.append("no cards")
    seen_text, per_sub = set(), {}
    for i, c in enumerate(cards):
        w = f"card {i + 1} (r/{c.get('subreddit', '?')})"
        if c.get("kind") not in ("thread", "search"):
            bad.append(f"{w}: kind must be thread or search")
        if not str(c.get("url", "")).startswith("https://www.reddit.com/r/"):
            bad.append(f"{w}: url is not a reddit.com subreddit link")
        if c.get("kind") == "search" and not d.get("allow_search"):
            bad.append(f"{w}: search card (Ben 2026-11-23: direct post links only; drop it)")
        if c.get("kind") == "thread":
            if not THREAD_URL.match(str(c.get("url", ""))):
                bad.append(f"{w}: thread card url must open the post itself (reddit.com/r/<sub>/comments/<id>/...)")
            if d.get("consolidated"):
                continue  # Ben 2026-12-04: one catch-up email of every past direct link; age is stated on each card
            try:
                age = (datetime.date.fromisoformat(d["as_of"]) - datetime.date.fromisoformat(c["found"])).days
                if age > FRESH_DAYS:
                    bad.append(f"{w}: direct link is {age} days old (over {FRESH_DAYS}); the post may be gone, use a fresher one or a search card")
            except (KeyError, ValueError):
                bad.append(f"{w}: thread card needs found and as_of dates (YYYY-MM-DD)")
        rb = c.get("rules_bullets")
        if str(c.get("rules") or "").startswith("saved"):
            if not isinstance(rb, list) or not 2 <= len(rb) <= 3 or any(not str(b).strip() or len(str(b).split()) > 20 for b in rb):
                bad.append(f"{w}: rules are saved for this group, so rules_bullets needs 2 or 3 short bullets (20 words or fewer each) taken from the saved copy")
        elif rb:
            bad.append(f"{w}: rules_bullets given but no saved rules copy (rules must be 'saved <date>'); never write a group's rules from memory")
        if c.get("mark_url") and not MARK_URL.match(str(c["mark_url"])):
            bad.append(f"{w}: mark_url must be the link portal_reddit_add returned (https://pickme-ai.com/portals/posted/?t=...)")
        text = " ".join(c.get("text") or [])
        if len(str(c.get("value", "")).split()) < 5:
            bad.append(f"{w}: no value line (why this answer is worth posting)")
        if len(text.split()) < 25:
            bad.append(f"{w}: answer under 25 words")
        if len(text.split()) > 170:
            bad.append(f"{w}: answer over 170 words")
        for p in PITCH:
            if re.search(p, text, flags=re.I):
                bad.append(f"{w}: pitch or contact detail in the answer ({p})")
        if d.get("mode", "warm-up") == "warm-up":
            for name in d.get("forbidden") or []:
                if name and re.search(re.escape(name), text, flags=re.I):
                    bad.append(f"{w}: business name '{name}' in a warm-up answer")
        key = re.sub(r"\W+", " ", text.lower())[:120]
        if key in seen_text:
            bad.append(f"{w}: same text as another card")
        seen_text.add(key)
        per_sub[c.get("subreddit")] = per_sub.get(c.get("subreddit"), 0) + 1
    for sub, n in per_sub.items():
        if n > 2:
            bad.append(f"r/{sub}: {n} cards (2 a week at most in one subreddit)")
    if len(cards) > 5:
        bad.append(f"{len(cards)} cards (5 a week at most)")
    return bad


LABEL = 'font-size:13px;letter-spacing:1.5px;text-transform:uppercase;color:#6b7280;font-weight:bold;'


def ordered(d: dict) -> dict:
    """Direct post links first, then the search fallbacks (stable within each group)."""
    d = dict(d)
    d["cards"] = sorted(d.get("cards") or [], key=lambda c: c.get("kind") != "thread")
    return d


SITEWIDE_BULLETS = ["Answer the question first. Be useful, not a pitch.",
                    "No business name, no link, no contact detail.",
                    "One answer per post. Do not start a new thread."]


def rules_bullets(c: dict) -> tuple:
    """(heading, bullets) shown above the answer (Ben 2026-12-09: quick rules, a few bullets, then the answer)."""
    r = str(c.get("rules") or "sitewide")
    if r.startswith("saved") and c.get("rules_bullets"):
        return f"Quick rules for r/{c.get('subreddit', '')} (from its own rules, {r})", list(c["rules_bullets"])
    return f"Quick rules (Reddit's general rules; r/{c.get('subreddit', '')}'s own rules are not saved yet)", SITEWIDE_BULLETS


def rules_line(c: dict, owner: bool = False) -> str:
    r = str(c.get("rules") or "sitewide")
    if owner:
        return "Keep it helpful. No business name and no link in this one."
    if r.startswith("saved"):
        return f"Checked against this group's own rules ({r})."
    return "This group's own rules are not saved; written to Reddit's sitewide rules and the strict default (no business name, no link, no self-promotion)."


def build_html(d: dict) -> str:
    d = ordered(d)
    e = html.escape
    out = ['<div style="background:#f3f1ec;padding:24px 12px;font-family:Helvetica,Arial,sans-serif;color:#1d1d1f;">',
           '<div style="max-width:600px;margin:0 auto;background:#ffffff;border-radius:10px;overflow:hidden;">',
           '<div style="border-bottom:3px solid #111827;padding:22px 28px 14px;">',
           '<div style="font-size:12px;letter-spacing:2px;text-transform:uppercase;color:#b45309;font-weight:bold;">This week on Reddit</div>',
           f'<div style="font-size:24px;font-weight:bold;margin-top:6px;color:#111827;">{e(d["business"])}</div>',
           f'<div style="font-size:13px;color:#6b7280;margin-top:4px;">{e(d["date_line"])} &middot; a 2-minute read</div></div>',
           '<div style="padding:24px 28px;font-size:16px;line-height:1.55;">',
           f'<p style="margin:0 0 14px;">Good morning {e("Ben" if d.get("audience", "ben") == "ben" else d["name"])},</p>',
           f'<div style="background:#fef3c7;border-left:4px solid #f59e0b;padding:12px 16px;border-radius:6px;margin:0 0 22px;"><b>The short version:</b> {e(d["short_version"])}</div>']
    if d.get("what_asked"):
        out += [f'<div style="{LABEL}margin:0 0 6px;">What people ask</div>', f'<p style="margin:0 0 22px;">{e(d["what_asked"])}</p>']
    out += [f'<div style="{LABEL}margin:0 0 6px;">Why it matters</div>', '<ul style="margin:0 0 22px;padding-left:20px;">',
            f'<li style="margin-bottom:6px;"><b>AI reads Reddit.</b> {e(d["why_1"])}</li>',
            '<li><b>It keeps working.</b> A good Reddit answer stays up and keeps getting read for months.</li></ul>']
    if d.get("setup"):
        out.append(f'<div style="{LABEL}margin:0 0 6px;">Before you start (one time)</div><ol style="margin:0 0 22px;padding-left:20px;">')
        out += [f'<li style="margin-bottom:6px;"><b>{e(s["bold"])}</b> {e(s["text"])}</li>' for s in d["setup"]]
        out.append('</ol>')
    n = len(d["cards"])
    out.append(f'<div style="{LABEL}margin:0 0 8px;">This week\'s {n} answers</div>')
    who = f'You, from {e(d["account"])}' if d.get("account") else "You, from your own Reddit account"
    if d.get("audience", "ben") == "ben":
        who = e(d.get("poster") or who)
    for i, c in enumerate(d["cards"], 1):
        out.append('<div style="border:1px solid #e5e7eb;border-radius:8px;padding:16px 18px;margin:0 0 16px;">')
        out.append(f'<div style="font-size:12px;font-weight:bold;color:#ff4500;">{i} of {n} &middot; r/{e(c["subreddit"])}</div>')
        if c["kind"] == "thread":
            out.append(f'<div style="font-size:17px;font-weight:bold;margin:4px 0 6px;">{e(c["title"])}</div>')
            out.append(f'<div style="font-size:14px;margin-bottom:8px;"><a href="{e(c["url"])}" style="display:inline-block;border:2px solid #c2410c;color:#c2410c;padding:8px 14px;border-radius:6px;text-decoration:underline;font-weight:bold;font-size:16px;">TAP HERE: open this Reddit post</a></div>')
            out.append(f'<div style="font-size:12px;color:#6b7280;margin-bottom:8px;word-break:break-all;">Or copy this link: <a href="{e(c["url"])}" style="color:#1d4ed8;text-decoration:underline;">{e(c["url"])}</a></div>')
            out.append(f'<div style="font-size:13px;color:#6b7280;margin-bottom:10px;">Direct link, posted {e(c.get("posted", ""))}. If it is gone or locked, skip it. <b>Who posts:</b> {who}</div>')
        else:
            out.append(f'<div style="font-size:17px;font-weight:bold;margin:4px 0 6px;">{e(c["title"])}</div>')
            out.append(f'<div style="font-size:14px;margin-bottom:8px;"><a href="{e(c["url"])}" style="color:#b45309;font-weight:bold;">Open the newest posts about this</a></div>')
            out.append(f'<div style="font-size:13px;color:#6b7280;margin-bottom:10px;">No direct post this time. Pick the newest post that fits. Skip any that is locked or more than a week old. <b>Who posts:</b> {who}</div>')
        if c.get("note"):
            out.append(f'<div style="font-size:13px;color:#92400e;background:#fffbeb;padding:8px 10px;border-radius:6px;margin-bottom:10px;">{e(c["note"])}</div>')
        rh, rbs = rules_bullets(c)
        out.append(f'<div style="border:1px solid #d1d5db;border-radius:6px;padding:10px 12px;margin-bottom:12px;"><div style="font-size:13px;font-weight:bold;color:#111827;margin-bottom:4px;">{e(rh)}</div><ul style="margin:0;padding-left:18px;font-size:14px;color:#374151;">' + "".join(f'<li style="margin-bottom:2px;">{e(b)}</li>' for b in rbs) + '</ul></div>')
        out.append('<div style="font-size:13px;font-weight:bold;margin-bottom:6px;">Your answer (put it in your own words first):</div>')
        out.append('<div style="background:#f9fafb;border-left:3px solid #9ca3af;padding:12px 14px;font-size:15px;color:#374151;">')
        out += [f'<p style="margin:0 0 10px;">{e(p)}</p>' for p in c["text"]]
        out.append('</div>')
        out.append(f'<div style="font-size:14px;color:#065f46;background:#ecfdf5;padding:8px 10px;border-radius:6px;margin-top:10px;"><b>Value:</b> {e(c["value"])}</div>')
        if c.get("mark_url"):
            out.append(f'<div style="font-size:14px;margin-top:12px;"><a href="{e(c["mark_url"])}" style="display:inline-block;border:2px solid #065f46;color:#065f46;padding:8px 14px;border-radius:6px;text-decoration:underline;font-weight:bold;font-size:16px;">DONE? TAP HERE: mark as posted</a></div>')
            out.append('<div style="font-size:13px;color:#6b7280;margin-top:4px;">Tap it after you post. It counts the post in your PickMe AI portal.</div>')
        out.append('</div>')
    s = d.get("score")
    if s:
        out += [f'<div style="{LABEL}margin:8px 0 8px;">Your AI score</div>',
                '<div style="background:#ecfdf5;border-radius:8px;padding:14px 18px;margin:0 0 22px;">',
                f'<span style="font-size:26px;font-weight:bold;color:#047857;">{e(s["now"])}</span>',
                f'<span style="font-size:14px;color:#374151;"> AI answers named you ({e(s["date"])})</span><br>',
                f'<span style="font-size:14px;color:#374151;">{e(s.get("context", ""))} Give it about 3 weeks before judging.</span></div>']
    ben = d.get("audience", "ben") == "ben"
    out.append(f'<div style="{LABEL}margin:0 0 6px;">{"Needs you" if ben else "Your to-dos"}</div><div style="margin:0 0 24px;">')
    out += [f'<div style="margin-bottom:6px;">&#9744; <b>{e(t["bold"])}</b> {e(t["text"])}</div>' for t in d["todos"]]
    out.append('</div>')
    if ben:
        out.append('<p style="margin:0;color:#6b7280;">the agent</p>')
    else:
        out += ['<p style="margin:0 0 18px;">PickMe AI is excited to bring you more customers, and more revenue, by making sure you show up when people ask AI where to go.</p>',
                '<p style="margin:0;">Sincerely,<br>Ben<br>PickMe AI &middot; <a href="https://pickme-ai.com" style="color:#111827;">PickMe-AI.com</a></p>']
    out.append('</div></div></div>')
    return "\n".join(out)


def build_text(d: dict) -> str:
    d = ordered(d)
    ben = d.get("audience", "ben") == "ben"
    L = [f'THIS WEEK ON REDDIT: {d["business"]} ({d["date_line"]}, a 2-minute read)', "", f'Good morning {"Ben" if ben else d["name"]},', "",
         f'The short version: {d["short_version"]}', ""]
    if d.get("what_asked"):
        L += ["WHAT PEOPLE ASK", d["what_asked"], ""]
    L += ["WHY IT MATTERS", f'- AI reads Reddit. {d["why_1"]}', "- It keeps working. A good Reddit answer stays up and keeps getting read for months.", ""]
    if d.get("setup"):
        L += ["BEFORE YOU START (ONE TIME)"] + [f'{i}. {s["bold"]} {s["text"]}' for i, s in enumerate(d["setup"], 1)] + [""]
    n = len(d["cards"])
    who = f'You, from {d["account"]}' if d.get("account") else "You, from your own Reddit account"
    if ben:
        who = d.get("poster") or who
    L.append(f"THIS WEEK'S {n} ANSWERS")
    for i, c in enumerate(d["cards"], 1):
        L += ["", f'{i} of {n}: r/{c["subreddit"]}: {c["title"]}']
        if c["kind"] == "thread":
            L += [f'Open the post: {c["url"]}', f'Direct link, posted {c.get("posted", "")}. If it is gone or locked, skip it. Who posts: {who}']
        else:
            L += [f'Open the newest posts about this: {c["url"]}', f"No direct post this time. Pick the newest post that fits. Skip any that is locked or more than a week old. Who posts: {who}"]
        if c.get("note"):
            L.append(f'Note: {c["note"]}')
        rh, rbs = rules_bullets(c)
        L += [rh + ":"] + [f"- {b}" for b in rbs] + [""]
        L += ["Your answer (put it in your own words first):", ""] + [p + "\n" for p in c["text"]] + [f'Value: {c["value"]}', ""]
        if c.get("mark_url"):
            L += [f'Done? Mark it as posted (it counts in your portal): {c["mark_url"]}', ""]
    s = d.get("score")
    if s:
        L += ["YOUR AI SCORE", f'{s["now"]} AI answers named you ({s["date"]}). {s.get("context", "")} Give it about 3 weeks before judging.', ""]
    L += ["NEEDS YOU" if ben else "YOUR TO-DOS"] + [f'[ ] {t["bold"]} {t["text"]}' for t in d["todos"]]
    if ben:
        return "\n".join(L + ["", "the agent"])
    L += ["", "PickMe AI is excited to bring you more customers, and more revenue, by making sure you show up when people ask AI where to go.", "",
          "Sincerely,", "Ben", "PickMe AI", "PickMe-AI.com (https://pickme-ai.com)"]
    return "\n".join(L)


def self_test() -> None:
    good = {"allow_search": True, "business": "Test Shop", "name": "Sam", "date_line": "Week of January 1, 2027", "short_version": "Five short answers.", "what_asked": "x",
            "why_1": "y", "account": "u/sam", "mode": "warm-up", "forbidden": ["Test Shop"],
            "cards": [{"kind": "search", "subreddit": "boston", "title": "People asking about fades", "url": search_url("boston", "fade barber"), "value": "A question people ask every week in this group.",
                       "text": ["Tell the barber where you want the fade to start, low, mid or high, and how short at the bottom. " * 3]}],
            "todos": [{"bold": "Post one a day.", "text": "Then send me the links."}]}
    assert lint(good) == [], lint(good)
    assert "restrict_sr=1&sort=new" in good["cards"][0]["url"]
    bad = json.loads(json.dumps(good))
    bad["cards"][0]["text"] = ["Come to Test Shop, DM me at 617-555-1212 — great question! " * 3]
    probs = " | ".join(lint(bad))
    for must in ("long dash", "exclamation", "great question", "business name", "pitch"):
        assert must in probs, (must, probs)
    th = {"kind": "thread", "subreddit": "boston", "title": "Where to get a skin fade", "url": "https://www.reddit.com/r/boston/comments/abc123/where_to_get_a_skin_fade/",
          "posted": "today", "found": "2027-01-01", "rules": "saved 2026-12-20", "rules_bullets": ["No self-promotion outside the weekly thread.", "Be civil."], "value": "A fresh post asking exactly this question.",
          "text": ["Ask for a skin fade and say how high you want it to start, then bring a photo so there is no guessing. " * 2]}
    good["as_of"] = "2027-01-01"; good["cards"].append(th)
    assert lint(good) == [], lint(good)
    assert build_text(good).index("Open the post:") < build_text(good).index("Open the newest posts")
    stale = json.loads(json.dumps(good)); stale["cards"][1]["found"] = "2026-12-25"
    assert any("days old" in p for p in lint(stale))
    wrong = json.loads(json.dumps(good)); wrong["cards"][1]["url"] = search_url("boston", "fade")
    assert any("open the post itself" in p for p in lint(wrong))
    nos = json.loads(json.dumps(good)); nos.pop("allow_search")
    assert any("direct post links only" in p for p in lint(nos))
    h, t = build_html(good), build_text(good)
    assert "#ffffff;padding" not in h and "color:#ffffff" not in h, "white text is invisible when backgrounds are stripped"
    assert "TAP HERE" in h and ">https://www.reddit.com/r/boston/comments/abc123" in h
    assert "Quick rules for r/boston (from its own rules, saved 2026-12-20)" in t and "No self-promotion outside the weekly thread." in h
    assert "own rules are not saved yet" in t and "No business name, no link, no contact detail." in h
    nb = json.loads(json.dumps(good)); nb["cards"][-1].pop("rules_bullets")
    assert any("rules_bullets needs" in p for p in lint(nb))
    mem = json.loads(json.dumps(good)); mem["cards"][0]["rules_bullets"] = ["Made up rule one.", "Made up rule two."]
    assert any("never write a group's rules from memory" in p for p in lint(mem))
    good["audience"] = "owner"; h, t = build_html(good), build_text(good)
    assert "Value:" in h and "Good morning Sam," in h and "1 of 2" in h and "PickMe-AI.com" in t
    mk = json.loads(json.dumps(good)); mk["cards"][0]["mark_url"] = "https://pickme-ai.com/portals/posted/?t=" + "a1" * 24
    assert lint(mk) == [], lint(mk)
    assert "mark as posted" in build_html(mk) and "Mark it as posted" in build_text(mk)
    mk["cards"][0]["mark_url"] = "https://example.com/posted/?t=1"
    assert any("mark_url" in p for p in lint(mk))
    print("reddit_email self-test passed")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cards", nargs="?")
    ap.add_argument("--out", default=".")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        self_test()
        sys.exit(0)
    d = json.load(open(a.cards, encoding="utf-8"))
    problems = lint(d)
    if problems:
        print("NOT BUILT: fix these first")
        for p in problems:
            print(" -", p)
        sys.exit(2)
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "email.html"), "w", encoding="utf-8").write(build_html(d))
    open(os.path.join(a.out, "email.txt"), "w", encoding="utf-8").write(build_text(d))
    print(f'built: {len(d["cards"])} cards, lint clean -> {a.out}/email.html, email.txt')
