#!/usr/bin/env python3
"""Explore the ICD-11 MMS SQLite database from the command line."""

import argparse
import json
import os
import re
import sys
import sqlite3
from difflib import SequenceMatcher

from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.tree import Tree
from rich.text import Text
from rich import box

DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icd11_mms.db")
RESULTS_CACHE = os.path.join(
    os.environ.get("TMPDIR", "/tmp"),
    f"icd_last_results_{os.getuid()}_{os.getppid()}.json",
)
console = Console()


def wait_for_key():
    """Read one key from a terminal without requiring Enter."""
    if not sys.stdin.isatty():
        return
    import termios
    import tty

    fd = sys.stdin.fileno()
    previous = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        sys.stdin.read(1)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, previous)


def get_conn():
    if not os.path.exists(DB):
        console.print(f"[red]Database not found at[/red] {DB}")
        sys.exit(1)
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn


def find_one(cur, value):
    row = cur.execute(
        "SELECT * FROM entities WHERE code = ? OR id = ? LIMIT 1",
        (value, value),
    ).fetchone()
    if row:
        return row
    rows = cur.execute(
        "SELECT * FROM entities WHERE code LIKE ? ORDER BY code LIMIT 20",
        (f"{value}%",),
    ).fetchall()
    return rows if rows else None


def kind_color(kind):
    return {
        "chapter": "cyan",
        "block": "yellow",
        "window": "magenta",
        "category": "green",
        "root": "bold white",
    }.get(kind or "", "white")


def kind_icon(kind):
    return {
        "chapter": "\u25a0",
        "block": "\u25c6",
        "window": "\u25b2",
        "category": "\u2022",
        "root": "\u2605",
    }.get(kind, " ")


CURSES_KIND_COLORS = {
    "root": 4,
    "chapter": 2,
    "block": 5,
    "window": 6,
    "category": 3,
}


def _cache_results(results):
    """Save search results to temp file for numeric lookup."""
    data = [{"id": r["id"], "code": r["code"], "title": r["title"]} for r in results]
    try:
        with open(RESULTS_CACHE, "w") as f:
            json.dump({"results": data, "count": len(data)}, f)
    except OSError:
        pass


def _lookup_result(n):
    """Look up a result by 1-based index from cached search."""
    if n < 1:
        return None
    try:
        with open(RESULTS_CACHE) as f:
            cached = json.load(f)
        data = cached.get("results", cached) if isinstance(cached, dict) else cached
        if isinstance(data, list) and 1 <= n <= len(data):
            return data[n - 1]
    except (OSError, json.JSONDecodeError):
        pass
    return None


def interactive_select(items, title):
    """Arrow-key navigable selector using curses. Returns selected item or None."""
    if not items or not sys.stdout.isatty():
        return None
    try:
        import curses
    except ImportError:
        return None

    n = len(items)
    sel = 0
    stdscr = None

    try:
        stdscr = curses.initscr()
        curses.noecho()
        curses.cbreak()
        stdscr.keypad(True)

        if curses.has_colors():
            curses.start_color()
            curses.use_default_colors()
            curses.init_pair(1, -1, -1)
            curses.init_pair(2, curses.COLOR_CYAN, -1)
            curses.init_pair(3, curses.COLOR_GREEN, -1)
            curses.init_pair(4, curses.COLOR_WHITE, -1)
            curses.init_pair(5, curses.COLOR_YELLOW, -1)
            curses.init_pair(6, curses.COLOR_MAGENTA, -1)

        page_size = min(n, max(3, curses.LINES - 6))

        while True:
            max_y, max_x = stdscr.getmaxyx()
            stdscr.clear()

            stdscr.attron(curses.A_BOLD | curses.color_pair(2))
            stdscr.addstr(0, 2, title)
            stdscr.attroff(curses.A_BOLD | curses.color_pair(2))

            offset = max(0, min(sel - page_size // 2, n - page_size))

            for i in range(page_size):
                idx = offset + i
                if idx >= n:
                    break
                item = items[idx]
                code = (item["code"] or "")[:10]
                kind = item["class_kind"] or ""
                ttl = (item["title"] or "")[: max_x - 35]
                num = f"{idx+1:>3}."

                y = 2 + i
                line = f"  {num} {code:10} {kind:12} {ttl}"
                color = (
                    curses.color_pair(CURSES_KIND_COLORS.get(kind, 1))
                    if curses.has_colors()
                    else 0
                )

                if idx == sel:
                    stdscr.attron(curses.A_REVERSE | color)
                    stdscr.addstr(y, 0, line[: max_x - 1])
                    stdscr.attroff(curses.A_REVERSE | color)
                else:
                    stdscr.attron(color)
                    stdscr.addstr(y, 0, line[: max_x - 1])
                    stdscr.attroff(color)

            help_y = 2 + page_size + 1
            stdscr.attron(curses.A_DIM)
            stdscr.addstr(help_y, 2, "Up/Down navigate  Enter select  Esc cancel")
            stdscr.attroff(curses.A_DIM)

            legend_y = help_y + 1
            legend = (
                ("root", "Root"),
                ("chapter", "Chapter"),
                ("block", "Block"),
                ("window", "Window"),
                ("category", "Category"),
            )
            x = 2
            for kind, label in legend:
                text = f"{kind_icon(kind)} {label}"
                if x + len(text) >= max_x:
                    break
                color = (
                    curses.color_pair(CURSES_KIND_COLORS[kind])
                    if curses.has_colors()
                    else 0
                )
                stdscr.attron(color)
                stdscr.addstr(legend_y, x, text)
                stdscr.attroff(color)
                x += len(text) + 3

            stdscr.refresh()

            key = stdscr.getch()
            if key == curses.KEY_UP and sel > 0:
                sel -= 1
            elif key == curses.KEY_DOWN and sel < n - 1:
                sel += 1
            elif key == 27:
                return None
            elif key in (10, 13, ord("\n"), ord("\r")):
                return items[sel]

    finally:
        if stdscr:
            curses.echo()
            curses.nocbreak()
            stdscr.keypad(False)
            curses.endwin()


def interactive_browse(cur, items, title, opts):
    """Recursive browser: menu -> drill into children -> show details."""
    _cache_results(items)
    while True:
        picked = interactive_select(items, title)
        if not picked:
            return
        entity = find_one(cur, picked["code"] or picked["id"])
        if not entity or isinstance(entity, list):
            continue
        children = cur.execute(
            "SELECT c.id, c.code, c.title, c.class_kind FROM hierarchy h JOIN entities c ON h.child_id = c.id WHERE h.parent_id = ? ORDER BY c.code",
            (entity["id"],),
        ).fetchall()
        if children:
            interactive_browse(cur, children, f"{entity['code'] or ''} {entity['title']}", opts)
        else:
            show_entity_full(cur, entity, opts)
            console.print("\n[dim]Press any key to return …[/dim]")
            wait_for_key()


def interactive_search(cur, query, results, opts):
    """Search results with interactive drill-down."""
    display = results[: opts.limit]
    _cache_results(display)
    interactive_browse(cur, display, f"{len(display)} results for \u201c{query}\u201d", opts)
    if len(results) > opts.limit:
        console.print(f"  [dim]... and {len(results) - opts.limit} more matches[/dim]")


def resolve_entity(cur, query):
    entity = find_one(cur, query)
    if entity and not isinstance(entity, list):
        return entity, None
    return None, entity


def hierarchy_path(cur, entity_id):
    path = []
    current_id = entity_id
    while current_id:
        row = cur.execute(
            "SELECT e.id, e.code, e.title, e.class_kind FROM entities e WHERE e.id = ?",
            (current_id,),
        ).fetchone()
        if not row:
            break
        path.append(row)
        parent = cur.execute(
            "SELECT e.id FROM hierarchy h JOIN entities e ON h.parent_id = e.id WHERE h.child_id = ?",
            (current_id,),
        ).fetchone()
        current_id = parent["id"] if parent else None
    return list(reversed(path))


def find_context_definition(cur, entity_id):
    """Walk up hierarchy to find the nearest ancestor with a definition."""
    seen = set()
    current_id = entity_id
    while current_id and current_id not in seen:
        seen.add(current_id)
        row = cur.execute(
            "SELECT definition, title, class_kind, code FROM entities WHERE id = ?",
            (current_id,),
        ).fetchone()
        if row and row["definition"]:
            return row["definition"], row["title"], row["class_kind"], row["code"]
        parent = cur.execute(
            "SELECT h.parent_id FROM hierarchy h WHERE h.child_id = ?",
            (current_id,),
        ).fetchone()
        current_id = parent["parent_id"] if parent else None
    return None, None, None, None


def sibling_count(cur, entity_id):
    """Count siblings (other children of the same parent)."""
    parent = cur.execute(
        "SELECT h.parent_id FROM hierarchy h WHERE h.child_id = ?",
        (entity_id,),
    ).fetchone()
    if not parent:
        return 0
    count = cur.execute(
        "SELECT COUNT(*) FROM hierarchy WHERE parent_id = ?",
        (parent["parent_id"],),
    ).fetchone()[0]
    return count - 1


def show_entity_full(cur, entity, opts):
    kind = entity["class_kind"] or ""

    header = Text()
    if entity["code"]:
        header.append(f"{entity['code']}  ", style="cyan bold")
    header.append(entity["title"] or "", style="bold")
    header.append(f"  [{kind}]", style=kind_color(kind))

    sib_count = sibling_count(cur, entity["id"])
    if sib_count > 0:
        header.append(f"  ({sib_count} siblings)", style="dim")

    parts = [Panel(header, border_style=kind_color(kind))]

    # Hierarchy path
    hpath = hierarchy_path(cur, entity["id"])
    if len(hpath) > 1:
        path_parts = []
        for p in hpath[:-1]:
            pcode = p["code"] or ""
            pk = p["class_kind"] or ""
            path_parts.append(
                f"[{kind_color(pk)}]{pcode or kind_icon(pk)} {p['title']}[/{kind_color(pk)}]"
            )
        path_str = "  \u2192  ".join(path_parts)
        parts.append(
            Panel(path_str, title="Hierarchy", border_style="dim", padding=(0, 1))
        )

    if entity["browser_url"]:
        parts.append(f"[dim]URL:[/dim] {entity['browser_url']}")

    if entity["definition"]:
        parts.append(
            Panel(
                entity["definition"],
                title="Definition",
                border_style="green",
                padding=(1, 2),
            )
        )
    else:
        ctx_def, ctx_title, ctx_kind, ctx_code = find_context_definition(cur, entity["id"])
        if ctx_def:
            ctx_label = f"Context from [{kind_color(ctx_kind)}]{ctx_code or kind_icon(ctx_kind)} {ctx_title}[/{kind_color(ctx_kind)}]"
            parts.append(
                Panel(
                    ctx_def,
                    title=ctx_label,
                    border_style="dim",
                    padding=(1, 2),
                )
            )

    meta_items = []
    if entity["fully_specified_name"]:
        meta_items.append(
            f"[bold]Full name:[/bold] {entity['fully_specified_name']}"
        )
    if entity["block_id"]:
        meta_items.append(f"[bold]Block ID:[/bold] {entity['block_id']}")
    if entity["code_range"]:
        meta_items.append(f"[bold]Code range:[/bold] {entity['code_range']}")
    if entity["coding_note"]:
        meta_items.append(
            f"[bold]Coding note:[/bold] {entity['coding_note']}"
        )
    if entity["source"]:
        meta_items.append(f"[bold]Source:[/bold] {entity['source']}")
    if meta_items:
        parts.append(
            Panel("\n".join(meta_items), title="Details", border_style="blue")
        )

    def bullety(label, data, sep=" | "):
        if not data:
            return None
        items = [s.strip() for s in data.split(sep) if s.strip()]
        if not items:
            return None
        return Panel(
            "\n".join(f"  \u2022 {item}" for item in items),
            title=f"{label} ({len(items)})",
            border_style="dim",
        )

    for label, key, sep in [
        ("Synonyms", "synonyms", " | "),
        ("Inclusion terms", "inclusion", " | "),
        ("Exclusion terms", "exclusion", " | "),
        ("Narrower terms", "narrower_terms", " | "),
    ]:
        p = bullety(label, entity[key], sep)
        if p:
            parts.append(p)

    if entity["index_terms"]:
        terms = [
            s.strip()
            for s in entity["index_terms"].split(" | ")
            if s.strip()
        ]
        if terms:
            content = "\n".join(f"  \u2022 {t}" for t in terms)
            parts.append(
                Panel(
                    content,
                    title=f"Index terms ({len(terms)})",
                    border_style="dim",
                )
            )

    parents = cur.execute(
        "SELECT p.id, p.code, p.title, p.class_kind FROM hierarchy h JOIN entities p ON h.parent_id = p.id WHERE h.child_id = ?",
        (entity["id"],),
    ).fetchall()
    if parents:
        lines = []
        for p in parents:
            pk = p["class_kind"] or ""
            lines.append(
                f"  {p['code'] or ''}  [{kind_icon(pk)} {pk}] {p['title']}"
            )
        parts.append(Panel("\n".join(lines), title="Parents", border_style="cyan"))

    children = cur.execute(
        "SELECT c.id, c.code, c.title, c.class_kind FROM hierarchy h JOIN entities c ON h.child_id = c.id WHERE h.parent_id = ? ORDER BY c.code",
        (entity["id"],),
    ).fetchall()
    if children:
        kind_counts = {}
        for c in children:
            k = c["class_kind"] or "other"
            kind_counts[k] = kind_counts.get(k, 0) + 1
        summary = ", ".join(
            f"{v} {k}" for k, v in sorted(kind_counts.items())
        )
        lines = []
        for c in children[: opts.max_children]:
            ck = c["class_kind"] or ""
            lines.append(
                f"  {c['code'] or ''}  [{kind_icon(ck)} {ck}] {c['title']}"
            )
        if len(children) > opts.max_children:
            lines.append(
                f"  [dim]... and {len(children) - opts.max_children} more[/dim]"
            )
        parts.append(
            Panel(
                "\n".join(lines),
                title=f"Children ({len(children)} \u2014 {summary})",
                border_style="yellow",
            )
        )

    for p in parts:
        console.print(p)


def fuzzy_search(cur, query, limit=200):
    like = f"%{query}%"
    token_match = re.compile(
        rf"(?<![A-Za-z0-9]){re.escape(query)}(?![A-Za-z0-9])",
        re.IGNORECASE,
    )
    rows = cur.execute(
        """SELECT id, code, title, class_kind, definition, synonyms, index_terms
           FROM entities
           WHERE code LIKE ? OR title LIKE ? OR definition LIKE ?
              OR synonyms LIKE ? OR fully_specified_name LIKE ?
              OR index_terms LIKE ?
           LIMIT 200""",
        (like, like, like, like, like, like),
    ).fetchall()

    if not rows:
        return []

    def score(r):
        s = 0
        if r["code"] == query.upper():
            s += 1000
        elif r["code"] and query.upper() in r["code"]:
            s += 500
        if r["title"]:
            ratio = SequenceMatcher(
                None, query.lower(), r["title"].lower()
            ).ratio()
            s += int(ratio * 300)
        if r["definition"] and query.lower() in r["definition"].lower():
            s += 100
        if r["synonyms"] and query.lower() in r["synonyms"].lower():
            s += 80
        if r["index_terms"] and token_match.search(r["index_terms"]):
            s += 600
        return s

    return sorted(rows, key=score, reverse=True)


def show_search_results(query, results, opts):
    table = Table(box=box.SIMPLE, header_style="bold")
    table.add_column("#", style="dim", no_wrap=True)
    table.add_column("Code", style="cyan", no_wrap=True)
    table.add_column("Kind", style="white", no_wrap=True)
    table.add_column("Title", style="bold")

    for i, r in enumerate(results[: opts.limit], 1):
        kind = r["class_kind"] or ""
        table.add_row(
            str(i),
            r["code"] or "",
            f"[{kind_color(kind)}]{kind_icon(kind)} {kind}[/{kind_color(kind)}]",
            r["title"] or "",
        )

    _cache_results(results[: opts.limit])

    console.print()
    console.print(
        Panel(
            table,
            title=f"[bold]{len(results[:opts.limit])} results[/bold] for [italic]{query}[/italic]",
            border_style="blue",
            subtitle="[dim]icd <number> to explore[/dim]",
        )
    )
    if len(results) > opts.limit:
        console.print(
            f"  [dim]... and {len(results) - opts.limit} more matches[/dim]"
        )


def show_partial_matches(query, entities, cur=None, opts=None):
    _cache_results(entities)
    if sys.stdout.isatty() and cur and opts:
        interactive_search(cur, query, entities, opts)
        return
    lines = []
    for i, r in enumerate(entities, 1):
        lines.append(
            f"  {i:>3}. {r['code'] or ''}  [{kind_icon(r['class_kind'])} {r['class_kind']}] {r['title']}"
        )
    console.print(
        Panel(
            "\n".join(lines),
            title=f"Multiple codes starting with [italic]{query}[/italic]",
            border_style="yellow",
            subtitle="[dim]icd <number> to explore[/dim]",
        )
    )


def handle_default(query, opts):
    conn = get_conn()
    cur = conn.cursor()

    # Numeric lookup from last search results
    if query.isdigit():
        n = int(query)
        entry = _lookup_result(n)
        if entry:
            entity = find_one(cur, entry["code"] or entry["id"])
            if entity and not isinstance(entity, list):
                show_entity_full(cur, entity, opts)
                if sys.stdout.isatty() and opts:
                    children = cur.execute(
                        "SELECT c.id, c.code, c.title, c.class_kind FROM hierarchy h JOIN entities c ON h.child_id = c.id WHERE h.parent_id = ? ORDER BY c.code",
                        (entity["id"],),
                    ).fetchall()
                    if children:
                        interactive_browse(cur, children, f"{entity['code'] or ''} {entity['title']}", opts)
                conn.close()
                return
            console.print("[yellow]Cached result no longer in database.[/yellow]")
            conn.close()
            return
        console.print(f"[yellow]No cached results. Run a search first:[/yellow] icd <term>")
        conn.close()
        return

    entity = find_one(cur, query)
    if entity and not isinstance(entity, list):
        show_entity_full(cur, entity, opts)
        if sys.stdout.isatty() and opts:
            children = cur.execute(
                "SELECT c.id, c.code, c.title, c.class_kind FROM hierarchy h JOIN entities c ON h.child_id = c.id WHERE h.parent_id = ? ORDER BY c.code",
                (entity["id"],),
            ).fetchall()
            if children:
                interactive_browse(cur, children, f"{entity['code'] or ''} {entity['title']}", opts)
        conn.close()
        return

    if isinstance(entity, list):
        show_partial_matches(query, entity, cur, opts)
        conn.close()
        return

    results = fuzzy_search(cur, query)
    if results:
        if sys.stdout.isatty():
            interactive_search(cur, query, results, opts)
        else:
            show_search_results(query, results, opts)
    else:
        console.print(f"[yellow]No results for[/yellow] '{query}'")
    conn.close()


def cmd_stats(opts):
    conn = get_conn()
    cur = conn.cursor()

    total = cur.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
    cats = cur.execute(
        "SELECT COUNT(*) FROM entities WHERE class_kind = 'category'"
    ).fetchone()[0]
    blocks = cur.execute(
        "SELECT COUNT(*) FROM entities WHERE class_kind = 'block'"
    ).fetchone()[0]
    windows = cur.execute(
        "SELECT COUNT(*) FROM entities WHERE class_kind = 'window'"
    ).fetchone()[0]
    chapters = cur.execute(
        "SELECT COUNT(*) FROM entities WHERE class_kind = 'chapter'"
    ).fetchone()[0]
    rels = cur.execute("SELECT COUNT(*) FROM hierarchy").fetchone()[0]
    with_def = cur.execute(
        "SELECT COUNT(*) FROM entities WHERE definition IS NOT NULL"
    ).fetchone()[0]
    with_syn = cur.execute(
        "SELECT COUNT(*) FROM entities WHERE synonyms IS NOT NULL"
    ).fetchone()[0]
    leaf = cur.execute(
        "SELECT COUNT(*) FROM entities e WHERE NOT EXISTS (SELECT 1 FROM hierarchy h WHERE h.parent_id = e.id)"
    ).fetchone()[0]
    size = os.path.getsize(DB)
    release = cur.execute(
        'SELECT release_id FROM entities WHERE class_kind = "root" LIMIT 1'
    ).fetchone()[0]

    table = Table(box=box.SIMPLE, header_style="bold")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", style="bold")
    table.add_row("Release", release)
    table.add_row("Database", DB)
    table.add_row("Size", f"{size / 1024 / 1024:.1f} MB")
    table.add_row("Total entities", str(total))
    table.add_row("  Chapters", str(chapters))
    table.add_row("  Blocks", str(blocks))
    table.add_row("  Windows", str(windows))
    table.add_row("  Categories", str(cats))
    table.add_row("  Leaf nodes", str(leaf))
    table.add_row("Relationships", str(rels))
    table.add_row("With definitions", str(with_def))
    table.add_row("With synonyms", str(with_syn))

    console.print()
    console.print(
        Panel(table, title="ICD-11 MMS Statistics", border_style="blue")
    )
    conn.close()


def cmd_children(entity, opts):
    conn = get_conn()
    cur = conn.cursor()
    entity_rec = find_one(cur, entity)
    if isinstance(entity_rec, list):
        show_partial_matches(entity, entity_rec, cur, opts)
        conn.close()
        return
    if not entity_rec:
        console.print(f"[red]Entity not found:[/red] {entity}")
        conn.close()
        return

    children = cur.execute(
        "SELECT c.id, c.code, c.title, c.class_kind FROM hierarchy h JOIN entities c ON h.child_id = c.id WHERE h.parent_id = ? ORDER BY c.code",
        (entity_rec["id"],),
    ).fetchall()

    if not children:
        console.print("[yellow]No children (leaf node).[/yellow]")
        conn.close()
        return

    table = Table(
        box=box.SIMPLE,
        header_style="bold",
        title=f"[bold]{len(children)} children[/bold] of [{kind_color(entity_rec['class_kind'])}]{entity_rec['code'] or ''} {entity_rec['title']}[/{kind_color(entity_rec['class_kind'])}]",
    )
    table.add_column("Code", style="cyan", no_wrap=True)
    table.add_column("Kind", style="white", no_wrap=True)
    table.add_column("Title", style="bold")

    for c in children[: opts.max]:
        ck = c["class_kind"] or ""
        table.add_row(
            c["code"] or "",
            f"[{kind_color(ck)}]{kind_icon(ck)} {ck}[/{kind_color(ck)}]",
            c["title"] or "",
        )
    if len(children) > opts.max:
        console.print(
            f"  [dim]... and {len(children) - opts.max} more[/dim]"
        )

    console.print()
    console.print(table)
    conn.close()


def cmd_parents(entity, opts):
    conn = get_conn()
    cur = conn.cursor()
    entity_rec = find_one(cur, entity)
    if isinstance(entity_rec, list):
        show_partial_matches(entity, entity_rec, cur, opts)
        conn.close()
        return
    if not entity_rec:
        console.print(f"[red]Entity not found:[/red] {entity}")
        conn.close()
        return

    path = []
    current = entity_rec
    while current:
        path.append(current)
        parent = cur.execute(
            "SELECT e.* FROM hierarchy h JOIN entities e ON h.parent_id = e.id WHERE h.child_id = ?",
            (current["id"],),
        ).fetchone()
        current = parent

    root = path[-1]
    rk = root["class_kind"] or ""
    root_label = f"{root['code'] or ''}  [{kind_icon(rk)} {rk}] {root['title']}"
    tree = Tree(root_label, guide_style="dim")
    node = tree
    for p in reversed(path[:-1]):
        pk = p["class_kind"] or ""
        label = (
            f"{p['code'] or ''}  [{kind_icon(pk)} {pk}] {p['title']}"
        )
        node = node.add(label)

    console.print(
        Panel(
            tree,
            title=f"Path to root for {entity_rec['code'] or ''} {entity_rec['title']}",
            border_style="cyan",
        )
    )
    conn.close()


def cmd_tree(entity, opts):
    conn = get_conn()
    cur = conn.cursor()

    if entity:
        entity_rec = find_one(cur, entity)
        if isinstance(entity_rec, list):
            show_partial_matches(entity, entity_rec, cur, opts)
            conn.close()
            return
        if not entity_rec:
            console.print(f"[red]Entity not found:[/red] {entity}")
            conn.close()
            return
    else:
        entity_rec = cur.execute(
            "SELECT * FROM entities WHERE class_kind = 'root' LIMIT 1"
        ).fetchone()

    def build_rich_tree(node_id, max_depth, depth=0):
        if depth > max_depth:
            return None
        node = cur.execute(
            "SELECT * FROM entities WHERE id = ?", (node_id,)
        ).fetchone()
        if not node:
            return None
        children = cur.execute(
            "SELECT c.id FROM hierarchy h JOIN entities c ON h.child_id = c.id WHERE h.parent_id = ? ORDER BY c.code",
            (node_id,),
        ).fetchall()

        code = node["code"] or ""
        title = node["title"] or "(untitled)"
        nk = node["class_kind"] or "?"
        label = (
            f"[{kind_color(nk)}]{kind_icon(nk)}[/{kind_color(nk)}] {code} {title}"
            if code
            else title
        )

        t = Tree(label, guide_style="dim")
        for child in children:
            child_tree = build_rich_tree(
                child["id"], max_depth, depth + 1
            )
            if child_tree:
                t.add(child_tree)
        return t

    rich_tree = build_rich_tree(entity_rec["id"], opts.depth)
    if rich_tree:
        console.print()
        console.print(
            Panel(
                rich_tree,
                title=f"Tree for [bold]{entity_rec['code'] or ''} {entity_rec['title']}[/bold] (depth: {opts.depth})",
                border_style="green",
            )
        )
    conn.close()


def live_search(cur, query, limit=40):
    """Fast autocomplete search — SQL LIKE on code/title (returns dicts)."""
    q = query.strip().lower()
    if not q:
        return []
    seen = set()
    out = []

    def add(rows):
        for r in rows:
            key = r["code"] or str(r["id"])
            if key not in seen:
                seen.add(key)
                out.append(dict(r))
                if len(out) >= limit:
                    return True
        return False

    if add(cur.execute(
        "SELECT id, code, title, class_kind FROM entities WHERE LOWER(code) LIKE ? ORDER BY LENGTH(code), code LIMIT ?",
        (q + "%", limit),
    ).fetchall()):
        return out
    if add(cur.execute(
        "SELECT id, code, title, class_kind FROM entities WHERE LOWER(title) LIKE ? ORDER BY LENGTH(code), code LIMIT ?",
        (q + "%", limit),
    ).fetchall()):
        return out
    add(cur.execute(
        "SELECT id, code, title, class_kind FROM entities WHERE LOWER(title) LIKE ? OR LOWER(definition) LIKE ? LIMIT ?",
        ("%" + q + "%", "%" + q + "%", limit),
    ).fetchall())
    return out


def live_search_interface(cur, opts):
    """Google-style live autocomplete search in curses."""
    import curses, curses.ascii

    query = ""
    results = []
    sel = 0
    KINDS = {
        "root": "\u2605",
        "chapter": "\u25a0",
        "block": "\u25a4",
        "window": "\u25c8",
        "category": "\u2022",
    }

    stdscr = None
    try:
        stdscr = curses.initscr()
        curses.noecho()
        curses.cbreak()
        stdscr.keypad(True)
        if curses.has_colors():
            curses.start_color()
            curses.use_default_colors()
            curses.init_pair(1, curses.COLOR_CYAN, -1)
            curses.init_pair(2, curses.COLOR_GREEN, -1)
            curses.init_pair(3, curses.COLOR_YELLOW, -1)
            curses.init_pair(4, curses.COLOR_MAGENTA, -1)
            curses.init_pair(5, curses.COLOR_WHITE, -1)

        CK = {
            "root": 5,
            "chapter": 1,
            "block": 3,
            "window": 4,
            "category": 2,
        }
        LEGEND = (
            ("root", "root"),
            ("chapter", "chapter"),
            ("block", "block"),
            ("window", "window"),
            ("category", "category"),
        )

        while True:
            h, w = stdscr.getmaxyx()
            out_h = max(1, h - 6)
            max_offset = max(0, len(results) - out_h)
            offset = max(0, min(sel - out_h // 2, max_offset))

            stdscr.clear()

            stdscr.attron(curses.A_BOLD | curses.color_pair(1))
            stdscr.addstr(0, 2, "ICD-11  Live Search  (Esc: clear / quit)")
            stdscr.attroff(curses.A_BOLD | curses.color_pair(1))

            stdscr.addstr(2, 2, "\u203a " + query)

            for row, r in enumerate(results[offset : offset + out_h]):
                idx = offset + row
                y = row + 4
                kind = r.get("class_kind", "")
                mark = KINDS.get(kind, " ")
                code = (r.get("code", "") or "")[:10]
                ttl = (r.get("title", "") or "")[: w - 26]
                line = f" {mark}  {code:<10} {ttl}"
                cp = CK.get(kind, 5)
                emphasis = curses.A_BOLD if kind in ("root", "chapter") else curses.A_NORMAL
                style = curses.color_pair(cp) | emphasis

                if idx == sel:
                    stdscr.attron(curses.A_REVERSE | style)
                    stdscr.addstr(y, 2, line[: w - 3])
                    stdscr.attroff(curses.A_REVERSE | style)
                else:
                    stdscr.attron(style)
                    stdscr.addstr(y, 2, line[: w - 3])
                    stdscr.attroff(style)

            if query:
                stdscr.attron(curses.A_DIM | curses.color_pair(1))
                visible_start = offset + 1 if results else 0
                visible_end = min(offset + out_h, len(results))
                status = (
                    f"{visible_start}-{visible_end} of {len(results)}   "
                    "\u2191/\u2193 scroll   PgUp/PgDn page   Enter open   Esc clear"
                )
                stdscr.addstr(h - 2, 2, status[: w - 3])
                stdscr.attroff(curses.A_DIM | curses.color_pair(1))
                x = 2
                for kind, label in LEGEND:
                    text = f"{KINDS[kind]}={label}"
                    if x + len(text) >= w - 2:
                        break
                    style = curses.A_DIM | curses.color_pair(CK[kind])
                    stdscr.attron(style)
                    stdscr.addstr(h - 1, x, text)
                    stdscr.attroff(style)
                    x += len(text) + 2

            stdscr.move(2, len(query) + 4)
            stdscr.refresh()

            key = stdscr.getch()

            if key in (10, 13):
                if results and sel < len(results):
                    picked = results[sel]
                    curses.endwin()
                    stdscr = None
                    entity = find_one(cur, picked["code"] or picked["id"])
                    if entity and not isinstance(entity, list):
                        show_entity_full(cur, entity, opts)
                        console.print("\n[dim]Press any key to continue \u2026[/dim]")
                        wait_for_key()
                        children = cur.execute(
                            "SELECT c.id, c.code, c.title, c.class_kind FROM hierarchy h JOIN entities c ON h.child_id = c.id WHERE h.parent_id = ? ORDER BY c.code",
                            (entity["id"],),
                        ).fetchall()
                        if children:
                            interactive_browse(cur, children, f"{entity['code'] or ''} {entity['title']}", opts)
                    stdscr = curses.initscr()
                    curses.noecho()
                    curses.cbreak()
                    stdscr.keypad(True)
                    if curses.has_colors():
                        curses.start_color()
                        curses.use_default_colors()
                        curses.init_pair(1, curses.COLOR_CYAN, -1)
                        curses.init_pair(2, curses.COLOR_GREEN, -1)
                        curses.init_pair(3, curses.COLOR_YELLOW, -1)
                        curses.init_pair(4, curses.COLOR_MAGENTA, -1)
                        curses.init_pair(5, curses.COLOR_WHITE, -1)
            elif key == 27:
                if query:
                    query = ""
                    results = []
                    sel = 0
                else:
                    break
            elif key in (curses.KEY_BACKSPACE, 127, curses.ascii.BS):
                if query:
                    query = query[:-1]
                    results = live_search(cur, query) if query else []
                    sel = 0
            elif key == curses.KEY_UP:
                if sel > 0:
                    sel -= 1
            elif key == curses.KEY_DOWN:
                if sel < len(results) - 1:
                    sel += 1
            elif key == curses.KEY_HOME:
                sel = 0
            elif key == curses.KEY_END:
                sel = max(0, len(results) - 1) if results else 0
            elif key == curses.KEY_NPAGE:
                if results:
                    sel = min(sel + out_h, len(results) - 1)
            elif key == curses.KEY_PPAGE:
                if results:
                    sel = max(sel - out_h, 0)
            elif 32 <= key <= 126:
                query += chr(key)
                results = live_search(cur, query) if query else []
                sel = 0
    finally:
        if stdscr:
            curses.echo()
            curses.nocbreak()
            stdscr.keypad(False)
            curses.endwin()


def show_landing(opts):
    console.print()
    console.print(
        Panel(
            "[bold cyan]ICD-11 API Explorer[/bold cyan]\n"
            "[dim]Browse and search the WHO ICD-11 classification[/dim]",
            border_style="cyan",
        )
    )
    if not sys.stdout.isatty():
        return
    conn = get_conn()
    cur = conn.cursor()
    live_search_interface(cur, opts)
    conn.close()


def main():
    parser = argparse.ArgumentParser(
        description="Explore ICD-11 MMS SQLite database",
    )
    parser.add_argument(
        "what",
        nargs="*",
        help="ICD code, search term, or command",
    )
    parser.add_argument(
        "--limit",
        "-l",
        type=int,
        default=40,
        help="Max search results (default: 40)",
    )
    parser.add_argument(
        "--max-children",
        type=int,
        default=100,
        help="Max children to show (default: 100)",
    )
    parser.add_argument(
        "--depth",
        "-d",
        type=int,
        default=3,
        help="Tree depth (default: 3)",
    )
    parser.add_argument(
        "--max",
        type=int,
        default=100,
        help="Max items in list (default: 100)",
    )

    opts = parser.parse_args()

    if not opts.what:
        show_landing(opts)
        return

    first = opts.what[0]
    rest = opts.what[1:]

    dispatch = {
        "stats": lambda: cmd_stats(opts),
        "list": lambda: cmd_children(rest[0], opts) if rest else missing_arg("entity"),
        "children": lambda: cmd_children(rest[0], opts) if rest else missing_arg("entity"),
        "child": lambda: cmd_children(rest[0], opts) if rest else missing_arg("entity"),
        "up": lambda: cmd_parents(rest[0], opts) if rest else missing_arg("entity"),
        "parents": lambda: cmd_parents(rest[0], opts) if rest else missing_arg("entity"),
        "path": lambda: cmd_parents(rest[0], opts) if rest else missing_arg("entity"),
        "tree": lambda: cmd_tree(rest[0] if rest else None, opts),
    }

    if first in dispatch:
        dispatch[first]()
        return

    handle_default(" ".join(opts.what), opts)


def missing_arg(name):
    console.print(f"[red]Missing argument:[/red] {name}")


if __name__ == "__main__":
    main()
