"""Two-stage keyboard selection for the workspace trees."""

from PySide6.QtCore import QEvent, QItemSelection, QItemSelectionModel, QModelIndex, Qt, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QTreeView

from .design.motion import drop_feedback


class DirectorySelectionTree(QTreeView):
    copy_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self._all_next = False
        self._tree_keys = {}

    def viewportEvent(self, event):  # noqa: N802
        kind = event.type()
        if kind in (QEvent.Type.DragLeave, QEvent.Type.Drop, QEvent.Type.Hide):
            drop_feedback(self.viewport(), False)
        handled = super().viewportEvent(event)
        if kind == QEvent.Type.DragEnter and event.isAccepted():
            drop_feedback(self.viewport(), True)
        return handled

    def set_tree_bindings(self, bindings):
        from .shortcuts import sequences
        self._tree_keys = {key: sequences(bindings[key]) for key in ("select_all", "copy", "paste")}

    def matches_binding(self, event, command, standard):
        if command not in self._tree_keys:
            return event.matches(standard)
        return QKeySequence(event.keyCombination()) in self._tree_keys[command]

    def keyPressEvent(self, event):
        if self.matches_binding(event, "copy", QKeySequence.StandardKey.Copy):
            self._all_next = False
            event.accept()
            if not event.isAutoRepeat():
                self.copy_requested.emit()
            return
        if not self.matches_binding(event, "select_all", QKeySequence.StandardKey.SelectAll):
            if event.key() not in (Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Shift, Qt.Key.Key_Meta):
                self._all_next = False
            if event.matches(QKeySequence.StandardKey.SelectAll) or event.matches(QKeySequence.StandardKey.Copy):
                event.accept()
                return
            return super().keyPressEvent(event)
        event.accept()
        if event.isAutoRepeat():
            return
        self.select_directory_or_all()

    def select_directory_or_all(self):
        model = self.model()
        current = self.currentIndex().siblingAtColumn(0)
        whole = self._all_next
        parent = current.parent() if current.isValid() else QModelIndex()
        if not whole and current.isValid() and self.is_directory_index(current):
            parent = current
            self.expand(current)
        parents = [QModelIndex() if whole else parent]
        ranges = QItemSelection()
        while parents:
            p = parents.pop()
            rows = model.rowCount(p)
            if rows:
                ranges.select(model.index(0, 0, p), model.index(rows - 1, model.columnCount(p) - 1, p))
                if whole:
                    parents.extend(i for r in range(rows) if model.rowCount(i := model.index(r, 0, p)))
        self.selectionModel().select(ranges, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        self._all_next = True

    def is_directory_index(self, index):
        return self.model().node(index).is_dir

    def selectionChanged(self, selected, deselected):
        self._all_next = False
        super().selectionChanged(selected, deselected)

    def currentChanged(self, current, previous):
        self._all_next = False
        super().currentChanged(current, previous)

    def mousePressEvent(self, event):
        self._all_next = False
        super().mousePressEvent(event)

    def focusOutEvent(self, event):
        self._all_next = False
        super().focusOutEvent(event)

    def reset(self):
        self._all_next = False
        super().reset()
