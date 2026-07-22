"""LangGraph job-state checkpointing via a dedicated SQLite file.

Kept in a separate database file from app/persistence/database.py so the
checkpointer's own internal schema never collides with the application's
tables. When LANGGRAPH_AES_KEY is configured, checkpoint bytes are encrypted
at rest with Fernet (AES-128-CBC + HMAC) - optional defense-in-depth, since
job state can include extracted customer requirement text.
"""

import base64
import hashlib
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet
from langgraph.checkpoint.serde.base import SerializerProtocol
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver


def _derive_fernet_key(passphrase: str) -> bytes:
    digest = hashlib.sha256(passphrase.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


class EncryptedSerializer(SerializerProtocol):
    """Wraps the default JsonPlusSerializer, encrypting the payload bytes."""

    def __init__(self, passphrase: str) -> None:
        self._inner = JsonPlusSerializer()
        self._fernet = Fernet(_derive_fernet_key(passphrase))

    def dumps_typed(self, obj: Any) -> tuple[str, bytes]:
        type_str, raw = self._inner.dumps_typed(obj)
        return f"{type_str}+enc", self._fernet.encrypt(raw)

    def loads_typed(self, data: tuple[str, bytes]) -> Any:
        type_str, raw = data
        if type_str.endswith("+enc"):
            raw = self._fernet.decrypt(raw)
            type_str = type_str[: -len("+enc")]
        return self._inner.loads_typed((type_str, raw))


@asynccontextmanager
async def open_checkpointer(db_path: Path, aes_key: str | None = None):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    serde = EncryptedSerializer(aes_key) if aes_key else None
    async with AsyncSqliteSaver.from_conn_string(str(db_path)) as saver:
        if serde is not None:
            saver.serde = serde
        yield saver
