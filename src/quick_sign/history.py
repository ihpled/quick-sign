"""Undo / Redo history manager for document annotations."""

from __future__ import annotations

from .models import Annotation


class HistoryManager:
    """Snapshot-based Undo/Redo stack for annotation lists."""

    def __init__(self, max_steps: int = 80) -> None:
        self._max_steps = max_steps
        self._undo_stack: list[list[Annotation]] = []
        self._redo_stack: list[list[Annotation]] = []

    @staticmethod
    def _clone_state(annotations: list[Annotation]) -> list[Annotation]:
        return [ann.clone() for ann in annotations]

    def clear(self) -> None:
        self._undo_stack.clear()
        self._redo_stack.clear()

    def push(self, current_annotations: list[Annotation]) -> None:
        """Save current state BEFORE applying a mutating change."""
        self._undo_stack.append(self._clone_state(current_annotations))
        if len(self._undo_stack) > self._max_steps:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    @property
    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    def undo(self, current_annotations: list[Annotation]) -> list[Annotation] | None:
        if not self._undo_stack:
            return None
        self._redo_stack.append(self._clone_state(current_annotations))
        return self._undo_stack.pop()

    def redo(self, current_annotations: list[Annotation]) -> list[Annotation] | None:
        if not self._redo_stack:
            return None
        self._undo_stack.append(self._clone_state(current_annotations))
        return self._redo_stack.pop()
