"""`memory/episodic.py` looks `DB_PATH` up when a function runs, not at import.

A `db_path: Path = DB_PATH` default is evaluated once, at import, so a test
that patches `episodic.DB_PATH` never reached a function declared that way: it
kept reading `./episodic_memory.db` in the working directory, and failed with
"no such table" whenever a partial copy of that file was lying around.
"""

from __future__ import annotations

import inspect

from openexecutive.memory import episodic


def test_no_db_path_default_is_bound_at_import() -> None:
    """Guards the pattern rather than one function, so a new
    `db_path: Path = DB_PATH` cannot bring the trap back."""
    defaults = {
        name: inspect.signature(fn).parameters["db_path"].default
        for name, fn in inspect.getmembers(episodic, inspect.isfunction)
        if fn.__module__ == episodic.__name__
        and "db_path" in inspect.signature(fn).parameters
    }
    # Not vacuous. `_get_conn` is `utils.db.opener`'s, which resolves the path
    # on every call, so it is checked on its own.
    assert {"initialize_db", "list_initiatives"} <= defaults.keys()
    assert inspect.signature(episodic._get_conn).parameters["db_path"].default is None
    bound = sorted(
        name
        for name, default in defaults.items()
        if default is not None and default is not inspect.Parameter.empty
    )
    assert bound == []
