#!/usr/bin/env python3
"""Walk the local ICD-API and build a SQLite database of ICD-11 MMS."""

import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

API_BASE = "http://localhost:8080"
RELEASE = "2026-01"
LINEARIZATION = "mms"
LANG = "en"
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icd11_mms.db")
HEADERS = {
    "API-Version": "v2",
    "Accept-Language": LANG,
    "Accept": "application/json",
}
MAX_RETRIES = 3
RETRY_DELAY = 1


def fetch_entity(entity_id):
    uri = f"{API_BASE}/icd/release/11/{RELEASE}/{LINEARIZATION}/{entity_id}"
    for attempt in range(MAX_RETRIES):
        try:
            req = urllib.request.Request(uri, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read())
        except (urllib.error.HTTPError, urllib.error.URLError, OSError) as e:
            if attempt < MAX_RETRIES - 1:
                time.sleep(RETRY_DELAY * (attempt + 1))
            else:
                print(f"  Failed to fetch {entity_id}: {e}", file=sys.stderr)
                return None


def fetch_url(uri):
    for attempt in range(MAX_RETRIES):
        try:
            req = urllib.request.Request(uri, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read())
        except (urllib.error.HTTPError, urllib.error.URLError, OSError) as e:
            if attempt < MAX_RETRIES - 1:
                time.sleep(RETRY_DELAY * (attempt + 1))
            else:
                print(f"  Failed to fetch {uri}: {e}", file=sys.stderr)
                return None


def extract_text(obj, key):
    """Extract text value from JSON-LD language-tagged object or list."""
    val = obj.get(key)
    if val is None:
        return None
    if isinstance(val, list):
        texts = []
        for item in val:
            if isinstance(item, dict) and "@value" in item:
                texts.append(item["@value"])
            elif isinstance(item, str):
                texts.append(item)
            elif isinstance(item, dict) and "label" in item:
                texts.append(item["label"].get("@value", ""))
        return " | ".join(texts) if texts else None
    if isinstance(val, dict):
        return val.get("@value") or val.get("label", {}).get("@value")
    if isinstance(val, str):
        return val
    return str(val)


def extract_multi(obj, key):
    """Extract a list of string labels from an exclusion-like structure."""
    items = obj.get(key)
    if not items:
        return None
    if not isinstance(items, list):
        items = [items]
    labels = []
    for item in items:
        if isinstance(item, dict):
            if "label" in item:
                label = item["label"]
                if isinstance(label, dict) and "@value" in label:
                    labels.append(label["@value"])
                elif isinstance(label, str):
                    labels.append(label)
            elif "@value" in item:
                labels.append(item["@value"])
        elif isinstance(item, str):
            labels.append(item)
    return " | ".join(labels) if labels else None


def extract_id(entity):
    return entity.get("@id", "").rstrip("/").split("/")[-1]


def extract_parents(entity):
    parents = entity.get("parent", [])
    if not isinstance(parents, list):
        parents = [parents]
    return [p.rstrip("/").split("/")[-1] for p in parents if isinstance(p, str)]


def extract_children(entity):
    children = entity.get("child", [])
    if not isinstance(children, list):
        children = [children]
    return [c.rstrip("/").split("/")[-1] for c in children if isinstance(c, str)]


def extract_synonyms(entity):
    synonyms = entity.get("synonym") or entity.get("altLabel")
    if synonyms is None:
        return None
    if not isinstance(synonyms, list):
        synonyms = [synonyms]
    texts = []
    for s in synonyms:
        if isinstance(s, dict) and "@value" in s:
            texts.append(s["@value"])
        elif isinstance(s, str):
            texts.append(s)
    return " | ".join(texts) if texts else None


def main():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=OFF")
    c = conn.cursor()

    c.executescript("""
        CREATE TABLE IF NOT EXISTS entities (
            id TEXT PRIMARY KEY,
            code TEXT,
            title TEXT,
            class_kind TEXT,
            definition TEXT,
            fully_specified_name TEXT,
            block_id TEXT,
            code_range TEXT,
            browser_url TEXT,
            source TEXT,
            synonyms TEXT,
            inclusion TEXT,
            exclusion TEXT,
            narrower_terms TEXT,
            index_terms TEXT,
            coding_note TEXT,
            release_id TEXT
        );
        CREATE TABLE IF NOT EXISTS hierarchy (
            parent_id TEXT NOT NULL,
            child_id TEXT NOT NULL,
            PRIMARY KEY (parent_id, child_id)
        );
    """)
    c.executescript("""
        DELETE FROM hierarchy;
        DELETE FROM entities;
    """)
    conn.commit()

    # BFS walk starting from root children
    root = fetch_entity("")
    if root is None:
        root = fetch_entity("")
    if root is None:
        print("Failed to fetch root", file=sys.stderr)
        sys.exit(1)

    # Get top-level children from root
    # Actually the root is at /icd/release/11/2026-01/mms
    # We already fetched it. Let me fetch from the release URL
    # which we already know has 'child' array.

    # Fetch the root release node
    root_url = f"{API_BASE}/icd/release/11/{RELEASE}/{LINEARIZATION}"
    root_data = fetch_url(root_url)
    if root_data is None:
        print("Failed to fetch root release node", file=sys.stderr)
        sys.exit(1)

    root_id = extract_id(root_data)
    root_title = extract_text(root_data, "title")

    # Insert root entity
    c.execute(
        """INSERT OR IGNORE INTO entities
           (id, title, class_kind, release_id, browser_url)
           VALUES (?, ?, ?, ?, ?)""",
        (root_id, root_title, "root", RELEASE,
         root_data.get("browserUrl")),
    )

    # Collect all known children from root
    queue = extract_children(root_data)
    visited = {root_id}

    # Also process root's children relationship
    for child_id in extract_children(root_data):
        if root_id and child_id:
            c.execute(
                "INSERT OR IGNORE INTO hierarchy (parent_id, child_id) VALUES (?, ?)",
                (root_id, child_id),
            )

    processed = 0
    errors = 0

    while queue:
        entity_id = queue.pop(0)
        if entity_id in visited:
            continue
        visited.add(entity_id)

        entity = fetch_entity(entity_id)
        if entity is None:
            errors += 1
            continue

        parent_ids = extract_parents(entity)
        children = extract_children(entity)

        # Insert entity
        c.execute(
            """INSERT OR REPLACE INTO entities
               (id, code, title, class_kind, definition,
                fully_specified_name, block_id, code_range,
                browser_url, source, synonyms,
                inclusion, exclusion, narrower_terms, index_terms,
                coding_note, release_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                entity_id,
                entity.get("code"),
                extract_text(entity, "title"),
                entity.get("classKind"),
                extract_text(entity, "definition"),
                extract_text(entity, "fullySpecifiedName"),
                entity.get("blockId"),
                entity.get("codeRange"),
                entity.get("browserUrl"),
                entity.get("source"),
                extract_synonyms(entity),
                extract_multi(entity, "inclusion"),
                extract_multi(entity, "exclusion"),
                extract_multi(entity, "narrowerTerm"),
                extract_multi(entity, "indexTerm"),
                extract_text(entity, "codingNote"),
                RELEASE,
            ),
        )

        # Insert parent-child relationships
        for pid in parent_ids:
            if pid and entity_id:
                c.execute(
                    "INSERT OR IGNORE INTO hierarchy (parent_id, child_id) VALUES (?, ?)",
                    (pid, entity_id),
                )

        for cid in children:
            if entity_id and cid:
                c.execute(
                    "INSERT OR IGNORE INTO hierarchy (parent_id, child_id) VALUES (?, ?)",
                    (entity_id, cid),
                )

        # Add unvisited children to queue
        for child_id in children:
            if child_id not in visited and child_id not in queue:
                queue.append(child_id)

        processed += 1
        if processed % 100 == 0:
            conn.commit()
            print(f"  Processed {processed} entities, {errors} errors, queue: {len(queue)}", file=sys.stderr)

    conn.commit()

    # Create useful views
    c.executescript("""
        CREATE VIEW IF NOT EXISTS v_categories AS
        SELECT id, code, title, definition, class_kind
        FROM entities
        WHERE class_kind = 'category' AND code IS NOT NULL
        ORDER BY code;

        CREATE VIEW IF NOT EXISTS v_hierarchy_with_titles AS
        SELECT
            h.parent_id,
            p.title AS parent_title,
            p.code AS parent_code,
            h.child_id,
            c.title AS child_title,
            c.code AS child_code
        FROM hierarchy h
        LEFT JOIN entities p ON h.parent_id = p.id
        LEFT JOIN entities c ON h.child_id = c.id;
    """)
    conn.commit()

    # Stats
    total = c.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
    cats = c.execute("SELECT COUNT(*) FROM entities WHERE class_kind = 'category'").fetchone()[0]
    chapters = c.execute("SELECT COUNT(*) FROM entities WHERE class_kind = 'chapter'").fetchone()[0]
    blocks = c.execute("SELECT COUNT(*) FROM entities WHERE class_kind = 'block'").fetchone()[0]
    rels = c.execute("SELECT COUNT(*) FROM hierarchy").fetchone()[0]
    print(f"\nDone! {total} entities, {rels} relationships", file=sys.stderr)
    print(f"  Chapters: {chapters}, Blocks: {blocks}, Categories: {cats}", file=sys.stderr)
    print(f"  DB: {DB_PATH}", file=sys.stderr)

    conn.close()

    if errors:
        print(f"Completed with {errors} fetch errors", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
