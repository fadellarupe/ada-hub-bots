class Sink:
    """Destino de las operaciones confirmadas."""

    def add(self, op: dict, chat: str = "") -> str:
        raise NotImplementedError

    def delete(self, op_id: str, chat: str = "") -> None:
        raise NotImplementedError

    def summary(self, chat: str = "") -> str | None:
        return None
