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
    "feature_off": (
        "Эта возможность сейчас выключена на форуме. / This feature is currently switched off on the forum."
    ),
    "draft_limit": (
        "Слишком много черновиков: разберите ожидающие на сайте или подождите. "
        "/ Too many drafts: deal with the waiting ones on the site, or wait."
    ),
    "draft_uncertain": (
        "Неизвестно, сохранён ли черновик. Ничего не опубликовано. Не повторяйте сразу: пусть игрок откроет список "
        "https://politsim.com/index.php?mcp-drafts/ и проверит. / It is unknown whether the draft was stored. Nothing was "
        "published. Do not repeat at once: let the player check the list on the site."
    ),
    "publish_limit": (
        "Слишком много публикаций за час или ожидающих подтверждения. Этот вызов ничего не опубликовал; о прежнем скажет "
        "player_publish_status. / Too many publications this hour or too many waiting ones. This call published nothing; "
        "player_publish_status tells about an earlier one."
    ),
    "publish_wait": (
        "Форум просит паузу между сообщениями, ничего не опубликовано. Через полминуты повторите player_publish с теми же "
        "данными. / The forum asks for a pause between messages. Nothing was published. Repeat player_publish with the same "
        "arguments in half a minute."
    ),
    "publish_rejected": (
        "Форум не принял текст по своим правилам, ничего не опубликовано. / The forum's own rules refused the text. Nothing "
        "was published."
    ),
    "publish_changed": (
        "Ничего не опубликовано: место, текст, участники или права изменились после подготовки. Подготовьте заново и снова "
        "покажите игроку. / Nothing was published: the place, text, participants or rights have changed. Prepare again and "
        "show the player the new preview."
    ),
    "publish_expired": (
        "Ничего не опубликовано: срок подтверждения истёк. Подготовьте заново и снова покажите игроку. "
        "/ Nothing was published: the time is over. Prepare again and show the player the new preview."
    ),
    "publish_replaced": (
        "Ничего не опубликовано: для этого места уже подготовлен более новый текст. "
        "/ Nothing was published: a newer text has been prepared for the same place."
    ),
    "publish_duplicate": (
        "Этот же текст только что опубликован там же, второй раз он не опубликован. "
        "/ The same text has just been published in the same place; it was not published again."
    ),
    "publish_mismatch": (
        "Ничего не опубликовано: publish_id, token и what относятся к разным публикациям или искажены. Возьмите все три из "
        "одного ответа. / Nothing was published: publish_id, token and what do not belong together. Take all three from one answer."
    ),
    "publish_uncertain": (
        "Неизвестно, опубликовано ли. Не готовьте текст заново: спросите player_publish_status или повторите player_publish с "
        "теми же данными, второй публикации не будет. / It is unknown whether it was published. Do not prepare it again: ask "
        "player_publish_status, or repeat player_publish with the same arguments, which never publishes twice."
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
