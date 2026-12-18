"""Retained CollectionOp coordinator for native Anki demo-deck import.

Holds the temporary .apkg file until Anki's native import settles, refreshes
Anki's UI only after confirmed success, detaches widget callbacks cleanly on
dialog close without cancelling started CollectionOps, and never touches HTTP.
"""
from __future__ import annotations

import os
from typing import Any, Callable, Optional, Tuple

from ..core.public_resources import (
    DemoDeckEntry,
    MIN_SUPPORTED_ANKI_VERSION,
    is_anki_version_supported,
    parse_anki_version,
)
from ..services.public_resources import safe_unlink

_ACTIVE_DECK_IMPORTS: set["PublicDeckImportCoordinator"] = set()


def _collection_is_open(col: Any) -> bool:
    return col is not None and (not hasattr(col, "db") or col.db is not None)


def detect_runtime_anki_version() -> Optional[str]:
    """Read the running Anki version without raising if Anki is unavailable."""
    try:
        from anki import buildinfo

        version = getattr(buildinfo, "version", None)
        if isinstance(version, str) and version.strip():
            return version.strip()
    except Exception:
        pass
    try:
        import anki

        version = getattr(anki, "__version__", None)
        if isinstance(version, str) and version.strip():
            return version.strip()
    except Exception:
        pass
    return None


def check_deck_import_eligibility(
    entry: Optional[DemoDeckEntry] = None,
    *,
    anki_version: Optional[str] = None,
) -> Tuple[bool, str]:
    """Verify Anki 23.10+ version floor and native package import API availability."""
    try:
        from aqt import mw
        from aqt.operations import CollectionOp
        from anki.collection import ImportAnkiPackageOptions, ImportAnkiPackageRequest
    except Exception:
        return (
            False,
            "Demo deck import requires Anki 23.10+ with the native package import API.",
        )

    if (
        mw is None
        or not _collection_is_open(getattr(mw, "col", None))
        or not callable(getattr(mw.col, "import_anki_package", None))
        or CollectionOp is None
        or ImportAnkiPackageOptions is None
        or ImportAnkiPackageRequest is None
    ):
        return (
            False,
            "Demo deck import requires Anki 23.10+ with the native package import API.",
        )

    current_version = (
        anki_version if anki_version is not None else detect_runtime_anki_version()
    )
    entry_min = entry.min_anki_version if entry is not None else MIN_SUPPORTED_ANKI_VERSION
    if not is_anki_version_supported(current_version, entry_min):
        floor_tuple = parse_anki_version(MIN_SUPPORTED_ANKI_VERSION) or (23, 10, 0)
        entry_tuple = parse_anki_version(entry_min) or floor_tuple
        required = entry_min if entry_tuple >= floor_tuple else MIN_SUPPORTED_ANKI_VERSION
        return (
            False,
            f"This demo deck requires Anki {required}+ (current: {current_version or 'unknown'}).",
        )
    return True, ""


class PublicDeckImportCoordinator:
    """Lifecycle-safe owner for a validated temporary .apkg passed to CollectionOp."""

    def __init__(
        self,
        package_path: str,
        deck_title: str,
        *,
        on_settled: Optional[Callable[[bool, str, Any], None]] = None,
        collection_parent: Any = None,
        expected_collection: Any = None,
    ) -> None:
        self.package_path = package_path
        self.deck_title = deck_title
        self._on_settled = on_settled
        self._collection_parent = collection_parent
        self.expected_collection = expected_collection
        self._detached = False
        self._settled = False
        self.phase = "READY"

    def detach_callbacks(self) -> None:
        """Detach UI callbacks on dialog close without cancelling a started import."""
        self._detached = True
        self._on_settled = None

    def start(self) -> bool:
        """Submit the native ImportAnkiPackageRequest via CollectionOp."""
        _ACTIVE_DECK_IMPORTS.add(self)
        if not self.package_path or not os.path.isfile(self.package_path):
            self._settle(
                ok=False,
                message=f"Demo deck package file is missing for '{self.deck_title}'.",
            )
            return False

        try:
            from aqt import mw
            from aqt.operations import CollectionOp
            from anki.collection import ImportAnkiPackageOptions, ImportAnkiPackageRequest
        except Exception:
            self._settle(
                ok=False,
                message="Demo deck import requires Anki 23.10+ with the native package import API.",
            )
            return False

        col = getattr(mw, "col", None) if mw is not None else None
        if (
            not _collection_is_open(col)
            or (self.expected_collection is not None and col is not self.expected_collection)
            or not callable(getattr(col, "import_anki_package", None))
        ):
            self._settle(
                ok=False,
                message="Anki collection is unavailable for demo deck import.",
            )
            return False

        if self.expected_collection is None:
            self.expected_collection = col

        package_path = self.package_path
        expected_col = self.expected_collection

        def operation(active_col):
            if not _collection_is_open(active_col) or (
                expected_col is not None and active_col is not expected_col
            ):
                raise RuntimeError("Anki collection closed before demo deck import ran")
            return active_col.import_anki_package(
                ImportAnkiPackageRequest(
                    package_path=package_path,
                    options=ImportAnkiPackageOptions(
                        merge_notetypes=True,
                        with_scheduling=False,
                        with_deck_configs=False,
                    ),
                )
            )

        try:
            parent = self._collection_parent if self._collection_parent is not None else mw
            op = CollectionOp(parent=parent, op=operation)
            op.success(self._succeeded).failure(self._failed)
        except Exception as exc:
            self._settle(
                ok=False,
                message=f"Could not start Anki demo deck import: {exc}",
            )
            return False

        self.phase = "IMPORTING"
        try:
            op.run_in_background(initiator=parent)
            return True
        except Exception as exc:
            self._failed(exc)
            return False

    def _succeeded(self, result: Any) -> None:
        if self._settled:
            return
        try:
            from aqt import mw

            if mw is not None and callable(getattr(mw, "reset", None)):
                mw.reset()
        except Exception:
            pass
        self._settle(
            ok=True,
            message=f"Demo deck '{self.deck_title}' imported into Anki.",
            result=result,
        )

    def _failed(self, exc: Any) -> None:
        if self._settled:
            return
        self._settle(
            ok=False,
            message=(
                f"Importing demo deck '{self.deck_title}' failed: {exc}. "
                "Anki may have already applied partial changes; inspect your collection before retrying."
            ),
            result=None,
        )

    def _settle(self, *, ok: bool, message: str, result: Any = None) -> None:
        if self._settled:
            return
        self._settled = True
        self.phase = "SETTLED"
        try:
            if not self._detached and self._on_settled is not None:
                try:
                    self._on_settled(ok, message, result)
                except Exception:
                    pass
        finally:
            safe_unlink(self.package_path)
            _ACTIVE_DECK_IMPORTS.discard(self)
