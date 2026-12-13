from PySide6.QtCore import QObject, Signal


class ChatProvider(QObject):
    statusChanged = Signal(str)
    authenticatedChanged = Signal(bool)
    error = Signal(str)
    delta = Signal(str)
    completed = Signal(str)
    loginReady = Signal(str)
    modelsChanged = Signal(list)
    quotaChanged = Signal(str)

    def connect_service(self) -> None:
        raise NotImplementedError

    def login(self) -> None:
        raise NotImplementedError

    def send(self, text: str, model: str = "", image_url: str = "") -> None:
        raise NotImplementedError

    def cancel(self) -> None:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError
