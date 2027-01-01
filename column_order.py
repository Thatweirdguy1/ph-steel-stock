"""Per-register column display ordering backed by the settings table."""

import json

SETTING_PREFIX = "column_order_v1:"


def setting_key(register):
    """Return the settings table key for a register's column order."""
    if not isinstance(register, str) or not register or register.strip() != register:
        raise ValueError("Register name must be a non-empty string.")
    return f"{SETTING_PREFIX}{register}"


def _normalize_columns(columns):
    """Validate and materialize (key, column) pairs preserving original items."""
    if isinstance(columns, (str, bytes, bytearray)):
        raise ValueError("Columns must be an iterable of (key, name) pairs.")
    try:
        items = list(columns)
    except TypeError as exc:
        raise ValueError("Columns must be an iterable of (key, name) pairs.") from exc

    normalized = []
    seen = set()
    for column in items:
        try:
            key, _name = column
        except (TypeError, ValueError) as exc:
            raise ValueError("Each column must be a (key, name) pair.") from exc
        if not isinstance(key, str) or not key:
            raise ValueError("Each column key must be a non-empty string.")
        if key in seen:
            raise ValueError(f"Duplicate column key: {key}.")
        seen.add(key)
        normalized.append((key, column))
    return normalized


def _load_saved_order(connection, register):
    """Read and validate the stored key sequence, returning None if absent/invalid."""
    row = connection.execute(
        "SELECT value FROM settings WHERE key=?",
        (setting_key(register),),
    ).fetchone()
    if row is None:
        return None
    try:
        saved = json.loads(row[0])
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(saved, list) or any(not isinstance(item, str) for item in saved):
        return None
    return saved


def ordered_columns(connection, register, columns):
    """Return columns ordered by the saved register preference.

    Tolerates hidden keys (saved keys absent from ``columns``) by skipping them
    and new keys (keys in ``columns`` absent from the saved order) by appending
    them in their original order.
    """
    normalized = _normalize_columns(columns)
    saved = _load_saved_order(connection, register)
    if saved is None:
        return [column for _, column in normalized]

    by_key = dict(normalized)
    result = []
    seen = set()
    for key in saved:
        if key in by_key and key not in seen:
            result.append(by_key[key])
            seen.add(key)
    for key, column in normalized:
        if key not in seen:
            result.append(column)
            seen.add(key)
    return result


def save_column_order(connection, register, columns, requested_keys):
    """Persist a register's column order in the settings table.

    An empty ``requested_keys`` clears the saved order (reset to default).
    Non-empty input must be an exact permutation of the keys in ``columns``;
    otherwise ``ValueError`` is raised without modifying the database.
    Executes within the caller's transaction (does not commit).
    """
    key = setting_key(register)
    normalized = _normalize_columns(columns)

    if isinstance(requested_keys, (str, bytes, bytearray)):
        raise ValueError("Requested column order must be a sequence of column keys.")
    try:
        requested = list(requested_keys)
    except TypeError as exc:
        raise ValueError("Requested column order must be a sequence of column keys.") from exc

    if not requested:
        connection.execute("DELETE FROM settings WHERE key=?", (key,))
        return [column for _, column in normalized]

    if any(not isinstance(item, str) for item in requested):
        raise ValueError("Requested column keys must be strings.")

    if len(set(requested)) != len(requested):
        seen = set()
        duplicates = []
        for item in requested:
            if item in seen and item not in duplicates:
                duplicates.append(item)
            seen.add(item)
        raise ValueError(f"Duplicate column keys in requested order: {', '.join(duplicates)}.")

    by_key = dict(normalized)
    expected = set(by_key)
    requested_set = set(requested)
    if requested_set != expected:
        unknown = [item for item in requested if item not in expected]
        missing = [col_key for col_key, _ in normalized if col_key not in requested_set]
        details = []
        if missing:
            details.append(f"missing: {', '.join(missing)}")
        if unknown:
            details.append(f"unknown: {', '.join(unknown)}")
        raise ValueError(f"Invalid column order permutation ({'; '.join(details)}).")

    encoded = json.dumps(requested, ensure_ascii=False, separators=(",", ":"))
    connection.execute(
        "INSERT INTO settings(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, encoded),
    )
    return [by_key[item] for item in requested]
