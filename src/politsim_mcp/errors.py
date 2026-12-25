"""The only error texts that ever reach an MCP client."""

MESSAGES = {
    "unknown_tool": "Такого инструмента нет. / No such tool.",
    "invalid_arguments": "Недопустимые аргументы. / Invalid arguments.",
    "rate_limited": "Слишком много запросов, повторите позже. / Too many requests, retry later.",
    "credential_rejected": (
        "Форум отклонил ключ: он неверен, отключён или истёк. "
        "/ The forum rejected the key: it is invalid, disabled or expired."
    ),
    "credential_not_allowed": (
        "Ключ или учётная запись не подходят: нужен отдельный ключ игрока с точным набором прав. "
        "/ This key or account does not fit: a dedicated player key with the exact scopes is required."
    ),
    "not_ready": (
        "Форум пока не поддерживает этот коннектор, доступ закрыт. "
        "/ The forum does not support this connector yet, access is closed."
    ),
    "not_available": "Не найдено или недоступно вам. / Not found or not accessible to you.",
    "upstream_error": (
        "Форум временно недоступен или ответил некорректно. / The forum is unavailable or sent a bad response."
    ),
    "internal_error": "Внутренняя ошибка коннектора. / Internal connector error.",
}


class Failure(Exception):
    """An anticipated failure. Carries a fixed code, never text from the forum."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code
