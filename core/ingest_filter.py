"""Read-only shortcut: observations that registering again would leave identical.

A repeated inventory of an unchanged library must not enter the Native writer:
each batch costs a transaction, a receipt and FULL-sync WAL writes. Anything new,
changed, repeated or contradictory still takes the normal route, which keeps
every review and conflict rule. This never decides an identity or a conflict.
"""
import json
from pathlib import Path

from core.ingest_review import CONFLICTS, canonical_hash, prepared as review_prepared
from core.library_results import collect_rows
from core.path_identity_registry import prepared

MAX_ROWS = 100
ORIGIN = ('origin_url', 'origin_site', 'artist')
NATIVE = ('id', 'path', 'hash_original', 'hash_mod', 'file_size')


def _noop(row, old):
    """The saved date is not compared: ingest keeps it for an existing copy."""
    if (old['filename'], old['file_size']) != (row['filename'], row['size']):
        return False
    digest = canonical_hash(row.get('hash_original'))
    if digest is not None and (old['hash_original'] is None or digest not in
            (canonical_hash(old['hash_original']), canonical_hash(old['hash_mod']))):
        return False
    # Only a missing origin would be filled in; a documented one is kept.
    return not any(old[name] is None and row.get(name) is not None for name in ORIGIN)


def _recorded(conn, rows, copies):
    """Paths whose identical contradiction is already open for review."""
    if not rows or not review_prepared(conn):
        return set()
    result = set()
    for path, raw in collect_rows(conn.execute(
            f"SELECT path,evidence_json FROM {CONFLICTS} WHERE status='open' "
            f"AND path IN ({','.join('?' * len(rows))})", list(rows))):
        evidence = json.loads(raw)
        native = {tuple(item[key] for key in NATIVE) for item in evidence['native']}
        current = {tuple(copy[key] for key in NATIVE) for copy in copies[path]}
        # Same observation against the same copies. Later curation of a copy does
        # not make it a different contradiction.
        if native and native == current and evidence['incoming'] == rows[path]:
            result.add(path)
    return result


def classify(conn, records):
    """Indexes needing no write: confirmed no-ops and already open reviews."""
    if type(records) not in (list, tuple) or len(records) > MAX_ROWS:
        raise ValueError('invalid_ingest_filter_batch')
    result = dict(unchanged=[], reviewed=[])
    # Prepared libraries also refresh physical evidence: keep the full route.
    if not records or prepared(conn):
        return result
    paths = [row['path'] for row in records]
    names = list(dict.fromkeys(paths))
    fields = (*NATIVE, 'filename', *ORIGIN, 'is_offline')
    active, offline = {}, {}
    for values in collect_rows(conn.execute(
            f"SELECT {','.join(fields)} FROM files WHERE path IN ({','.join('?' * len(names))})", names)):
        copy = dict(zip(fields, values))
        (offline if copy['is_offline'] else active).setdefault(copy['path'], []).append(copy)
    others = {}
    for index, row in enumerate(records):
        path = row['path']
        if paths.count(path) != 1:
            continue
        if path in active and len(active[path]) == 1 and _noop(row, active[path][0]):
            result['unchanged'].append(index)
        elif path in active or path in offline:
            others[path] = index
    known = _recorded(conn, {path: records[index] for path, index in others.items()},
                      {path: active.get(path) or offline[path] for path in others})
    result['reviewed'] = [index for path, index in others.items() if path in known]
    return result


def refreshed(batch, onerror):
    """Directory listings are hints: ask each file again before registering it.

    One unreadable file is reported; the valid rows of its batch continue.
    """
    rows = []
    for row in batch:
        try:
            info = Path(row['path']).stat()
        except FileNotFoundError:
            continue  # Unpublished since the listing; a new notice covers it.
        except OSError as exc:
            onerror(exc)
            continue
        rows.append(dict(row, size=info.st_size, created=getattr(info, 'st_birthtime', info.st_ctime)))
    return rows


def pending(service, records, cancel_event):
    """(records needing the ordinary route, unchanged count, open review count)."""
    known = service.read('get_ingest_no_ops', records, cancel_event=cancel_event)
    skip = {*known['unchanged'], *known['reviewed']}
    return ([row for index, row in enumerate(records) if index not in skip],
            len(known['unchanged']), len(known['reviewed']))
