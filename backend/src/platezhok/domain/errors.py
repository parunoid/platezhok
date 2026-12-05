class OrderError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class CsvRejected(OrderError):
    def __init__(self, code: str, document: object) -> None:
        super().__init__(code)
        self.document = document
