<?php
declare(strict_types=1);

header('Content-Type: application/json; charset=utf-8');
header('Access-Control-Allow-Origin: *');
header('Access-Control-Allow-Methods: GET');

const DB_PATH = __DIR__ . '/icd11_mms.db';

function json_out(array $payload, int $status = 200): void
{
    http_response_code($status);
    echo json_encode($payload, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
    exit;
}

function db(): SQLite3
{
    if (!is_readable(DB_PATH)) {
        json_out([
            'error' => 'Database not readable',
            'db_path' => DB_PATH,
        ], 500);
    }

    $db = new SQLite3(DB_PATH, SQLITE3_OPEN_READONLY);
    $db->exec('PRAGMA temp_store = MEMORY;');
    return $db;
}

function row_array(SQLite3Result $result): ?array
{
    $row = $result->fetchArray(SQLITE3_ASSOC);
    return $row === false ? null : $row;
}

function normalize_entity(array $row): array
{
    return [
        'id' => $row['id'] ?? '',
        'code' => $row['code'] ?? '',
        'title' => $row['title'] ?? '',
        'class_kind' => $row['class_kind'] ?? '',
        'definition' => $row['definition'] ?? '',
        'fully_specified_name' => $row['fully_specified_name'] ?? '',
        'block_id' => $row['block_id'] ?? '',
        'code_range' => $row['code_range'] ?? '',
        'browser_url' => $row['browser_url'] ?? '',
        'source' => $row['source'] ?? '',
        'synonyms' => $row['synonyms'] ?? '',
        'inclusion' => $row['inclusion'] ?? '',
        'exclusion' => $row['exclusion'] ?? '',
        'narrower_terms' => $row['narrower_terms'] ?? '',
        'index_terms' => $row['index_terms'] ?? '',
        'coding_note' => $row['coding_note'] ?? '',
        'release_id' => $row['release_id'] ?? '',
    ];
}

function fetch_entity(SQLite3 $db, string $value): ?array
{
    $stmt = $db->prepare(
        'SELECT * FROM entities WHERE code = :value OR id = :value LIMIT 1'
    );
    $stmt->bindValue(':value', $value, SQLITE3_TEXT);
    $row = row_array($stmt->execute());
    return $row ? normalize_entity($row) : null;
}

function fetch_path(SQLite3 $db, string $entity_id): array
{
    $path = [];
    $current = $entity_id;
    $guard = 0;

    while ($current !== '' && $guard < 30) {
        $entity = fetch_entity($db, $current);
        if (!$entity) {
            break;
        }
        $path[] = $entity;

        $stmt = $db->prepare(
            'SELECT parent_id FROM hierarchy WHERE child_id = :id ORDER BY parent_id LIMIT 1'
        );
        $stmt->bindValue(':id', $current, SQLITE3_TEXT);
        $parent = row_array($stmt->execute());
        if (!$parent || $parent['parent_id'] === $current) {
            break;
        }
        $current = (string)$parent['parent_id'];
        $guard++;
    }

    return array_reverse($path);
}

function resolve_exclusions(SQLite3 $db, string $exclusion_str): array
{
    if (!$exclusion_str) {
        return [];
    }

    $terms = array_map('trim', explode('|', $exclusion_str));
    $results = [];

    foreach ($terms as $term) {
        if ($term === '') {
            continue;
        }

        // Try exact title match first
        $stmt = $db->prepare(
            'SELECT id, code, title, class_kind, definition, browser_url
               FROM entities
              WHERE title = :term
              LIMIT 1'
        );
        $stmt->bindValue(':term', $term, SQLITE3_TEXT);
        $row = row_array($stmt->execute());

        if ($row) {
            $results[] = [
                'term' => $term,
                'id' => $row['id'],
                'code' => $row['code'] ?? '',
                'title' => $row['title'] ?? '',
                'class_kind' => $row['class_kind'] ?? '',
                'definition' => $row['definition'] ?? '',
                'browser_url' => $row['browser_url'] ?? '',
                'match_type' => 'exact',
            ];
            continue;
        }

        // Fuzzy match: title contains the term
        $wildcard = '%' . $term . '%';
        $stmt = $db->prepare(
            'SELECT id, code, title, class_kind, definition, browser_url
               FROM entities
              WHERE title LIKE :wildcard
              ORDER BY LENGTH(title)
              LIMIT 3'
        );
        $stmt->bindValue(':wildcard', $wildcard, SQLITE3_TEXT);
        $result = $stmt->execute();

        $best = null;
        while ($row = $result->fetchArray(SQLITE3_ASSOC)) {
            $t = $row['title'] ?? '';
            // Prefer shorter titles (more specific match)
            if ($best === null || strlen($t) < strlen($best['title'])) {
                $best = [
                    'term' => $term,
                    'id' => $row['id'],
                    'code' => $row['code'] ?? '',
                    'title' => $t,
                    'class_kind' => $row['class_kind'] ?? '',
                    'definition' => $row['definition'] ?? '',
                    'browser_url' => $row['browser_url'] ?? '',
                    'match_type' => 'fuzzy',
                ];
            }
        }

        if ($best) {
            $results[] = $best;
        } else {
            // No match found — keep the raw term
            $results[] = [
                'term' => $term,
                'id' => '',
                'code' => '',
                'title' => '',
                'class_kind' => '',
                'definition' => '',
                'browser_url' => '',
                'match_type' => 'unresolved',
            ];
        }
    }

    return $results;
}

function fetch_siblings(SQLite3 $db, string $entity_id, int $limit = 40): array
{
    // Find the parent of this entity
    $stmt = $db->prepare(
        'SELECT parent_id FROM hierarchy WHERE child_id = :id ORDER BY parent_id LIMIT 1'
    );
    $stmt->bindValue(':id', $entity_id, SQLITE3_TEXT);
    $parent = row_array($stmt->execute());

    if (!$parent || !$parent['parent_id']) {
        return [];
    }

    $parent_id = $parent['parent_id'];

    // Get all children of the parent (siblings + self)
    $stmt = $db->prepare(
        'SELECT e.id, e.code, e.title, e.class_kind, e.definition, e.exclusion, e.browser_url
           FROM hierarchy h
           JOIN entities e ON e.id = h.child_id
          WHERE h.parent_id = :parent_id
            AND e.id != :self_id
          ORDER BY
            CASE e.class_kind
              WHEN "chapter" THEN 1
              WHEN "block" THEN 2
              WHEN "window" THEN 3
              WHEN "category" THEN 4
              ELSE 5
            END,
            e.code,
            e.title
          LIMIT :limit'
    );
    $stmt->bindValue(':parent_id', $parent_id, SQLITE3_TEXT);
    $stmt->bindValue(':self_id', $entity_id, SQLITE3_TEXT);
    $stmt->bindValue(':limit', $limit, SQLITE3_INTEGER);
    $result = $stmt->execute();

    $rows = [];
    while ($row = $result->fetchArray(SQLITE3_ASSOC)) {
        $rows[] = normalize_entity($row);
    }
    return $rows;
}

function fetch_children(SQLite3 $db, string $entity_id, int $limit = 80): array
{
    $stmt = $db->prepare(
        'SELECT e.*
           FROM hierarchy h
           JOIN entities e ON e.id = h.child_id
          WHERE h.parent_id = :id
          ORDER BY
            CASE e.class_kind
              WHEN "chapter" THEN 1
              WHEN "block" THEN 2
              WHEN "window" THEN 3
              WHEN "category" THEN 4
              ELSE 5
            END,
            e.code,
            e.title
          LIMIT :limit'
    );
    $stmt->bindValue(':id', $entity_id, SQLITE3_TEXT);
    $stmt->bindValue(':limit', $limit, SQLITE3_INTEGER);
    $result = $stmt->execute();

    $rows = [];
    while ($row = $result->fetchArray(SQLITE3_ASSOC)) {
        $rows[] = normalize_entity($row);
    }
    return $rows;
}

function handle_stats(SQLite3 $db): void
{
    $kinds = [];
    $result = $db->query(
        'SELECT class_kind, COUNT(*) AS count
           FROM entities
          GROUP BY class_kind
          ORDER BY count DESC'
    );
    while ($row = $result->fetchArray(SQLITE3_ASSOC)) {
        $kinds[$row['class_kind'] ?: 'unknown'] = (int)$row['count'];
    }

    json_out([
        'db_path' => DB_PATH,
        'release' => $db->querySingle('SELECT release_id FROM entities WHERE release_id IS NOT NULL AND release_id != "" LIMIT 1'),
        'entities' => (int)$db->querySingle('SELECT COUNT(*) FROM entities'),
        'relationships' => (int)$db->querySingle('SELECT COUNT(*) FROM hierarchy'),
        'definitions' => (int)$db->querySingle('SELECT COUNT(*) FROM entities WHERE definition IS NOT NULL AND definition != ""'),
        'kinds' => $kinds,
    ]);
}

function handle_detail(SQLite3 $db): void
{
    $id = isset($_GET['id']) ? trim((string)$_GET['id']) : '';
    if ($id === '') {
        json_out(['error' => 'Missing id'], 400);
    }

    $entity = fetch_entity($db, $id);
    if (!$entity) {
        json_out(['error' => 'Entity not found'], 404);
    }

    json_out([
        'entity' => $entity,
        'path' => fetch_path($db, $entity['id']),
        'children' => fetch_children($db, $entity['id']),
        'exclusions' => resolve_exclusions($db, $entity['exclusion'] ?? ''),
        'siblings' => fetch_siblings($db, $entity['id']),
    ]);
}

function handle_search(SQLite3 $db): void
{
    $q = isset($_GET['q']) ? trim((string)$_GET['q']) : '';
    if (strlen($q) < 2) {
        json_out([
            'query' => $q,
            'results' => [],
            'time_ms' => 0,
            'count' => 0,
        ]);
    }

    $start = microtime(true);
    $wildcard = '%' . $q . '%';
    $prefix = $q . '%';

    $stmt = $db->prepare(
        'SELECT id, code, title, class_kind, definition, block_id, code_range, browser_url, release_id
           FROM entities
          WHERE code LIKE :wildcard
             OR title LIKE :wildcard
             OR id LIKE :wildcard
          ORDER BY
            CASE
              WHEN code = :exact THEN 1
              WHEN code LIKE :prefix THEN 2
              WHEN title LIKE :prefix THEN 3
              WHEN title LIKE :wildcard THEN 4
              ELSE 5
            END,
            CASE class_kind
              WHEN "chapter" THEN 1
              WHEN "block" THEN 2
              WHEN "window" THEN 3
              WHEN "category" THEN 4
              ELSE 5
            END,
            code,
            title
          LIMIT 100'
    );
    $stmt->bindValue(':wildcard', $wildcard, SQLITE3_TEXT);
    $stmt->bindValue(':exact', $q, SQLITE3_TEXT);
    $stmt->bindValue(':prefix', $prefix, SQLITE3_TEXT);

    $result = $stmt->execute();
    $rows = [];
    while ($row = $result->fetchArray(SQLITE3_ASSOC)) {
        $rows[] = normalize_entity($row);
    }

    json_out([
        'query' => $q,
        'results' => $rows,
        'time_ms' => round((microtime(true) - $start) * 1000, 2),
        'count' => count($rows),
        'db_path' => DB_PATH,
    ]);
}

try {
    $db = db();
    $action = isset($_GET['action']) ? trim((string)$_GET['action']) : 'search';

    if ($action === 'stats') {
        handle_stats($db);
    }
    if ($action === 'detail') {
        handle_detail($db);
    }
    handle_search($db);
} catch (Throwable $e) {
    json_out([
        'error' => 'Database error',
        'message' => $e->getMessage(),
        'db_path' => DB_PATH,
    ], 500);
}
