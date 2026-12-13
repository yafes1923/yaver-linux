"""Stable chat rows: streaming updates never recreate the entire QML view."""
from copy import deepcopy
from PySide6.QtCore import QAbstractListModel, QModelIndex, Qt


class MessageModel(QAbstractListModel):
    MessageRole = Qt.ItemDataRole.UserRole + 1

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows = []

    def roleNames(self):
        return {self.MessageRole: b'modelData'}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and role == self.MessageRole and 0 <= index.row() < len(self._rows):
            return self._rows[index.row()]
        return None

    def sync(self, messages):
        common = min(len(messages), len(self._rows))
        for row in range(common):
            if self._rows[row] != messages[row]:
                self._rows[row] = deepcopy(messages[row])
                self.dataChanged.emit(self.index(row), self.index(row), [self.MessageRole])
        if len(messages) > len(self._rows):
            first = len(self._rows)
            self.beginInsertRows(QModelIndex(), first, len(messages) - 1)
            self._rows.extend(deepcopy(messages[first:]))
            self.endInsertRows()
        elif len(messages) < len(self._rows):
            self.beginRemoveRows(QModelIndex(), len(messages), len(self._rows) - 1)
            del self._rows[len(messages):]
            self.endRemoveRows()
