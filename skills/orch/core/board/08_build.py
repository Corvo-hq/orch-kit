# ---------- build ----------

NO_DEP = re.compile(r"^\s*(沒有依賴|無依賴|不依賴|沒有|無|none|-)?\s*[。.]?\s*$", re.I)


def dep_count(d, t):
    """Open dependencies in the card's dep text. K12 / #34 count while that card is not Done (a PR: while it is not
    merged and its card not Done; a PR on no card counts). Text without references counts 1 unless it says 沒有依賴."""
    text = str(t.get("dep") or "")
    ks = [int(x) for x in re.findall(r"\bK(\d+)", text)]
    ns = [int(x) for x in re.findall(r"#(\d+)", text)]
    if not ks and not ns:
        return 0 if NO_DEP.match(text) else 1
    n = 0
    for k in ks:
        c = next((x for x in d["tasks"] if x["k"] == k), None)
        n += bool(c and c["s"] != "done")
    for p in ns:
        c = card_of_pr(d, p)
        n += not (c and (c["s"] == "done" or pr_state(c, p) == "merged"))
    return n


def todo_key(d, t):
    """Todo order (page and bp status): fewest open dependencies, then effort e (s < m < l, none last), then K."""
    return (dep_count(d, t), t["e"] if t.get("e") is not None else 1e9, t["k"])


def current_sprint(d):
    """s<N> for the highest <main>/.orch/sprint<N>.md, or None."""
    repo = d.get("cfg", {}).get("repo_dir")
    try:
        names = os.listdir(os.path.join(repo, ".orch")) if repo else []
    except OSError:
        return None
    ns = [int(m.group(1)) for m in (re.fullmatch(r"sprint(\d+)\.md", x) for x in names) if m]
    return f"s{max(ns)}" if ns else None


def fill_sprint(d):
    """A card not yet Done without a sprint tag gets the current sprint (backlog too)."""
    sp = current_sprint(d)
    if sp:
        for t in d["tasks"]:
            if t["s"] in ("backlog", "todo", "prog", "rev") and not t.get("sp"):
                t["sp"] = sp


def sprint_progress(d):
    """Cards tagged with the current sprint: Done / all, and how many sit in each column."""
    sp = current_sprint(d)
    cards = [t for t in d["tasks"] if sp and t.get("sp") == sp]
    if not cards:
        return None
    c = Counter(t["s"] for t in cards)
    return {"sp": sp, "done": c["done"], "total": len(cards), "cols": {k: c[k] for k in COLS}}


