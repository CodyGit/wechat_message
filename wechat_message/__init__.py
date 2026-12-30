# date: 2026-12-30 17:35
# author: cody
# description: wechat_message 公共 API 导出

"""wechat_message —— 微信 4.x 本地聊天记录导出库（Windows / macOS）。

快速使用::

    from wechat_message import WeChatClient

    client = WeChatClient()                    # 自动定位账号并加载缓存密钥
    sessions = client.list_sessions()
    msgs = client.get_messages("filehelper")
    client.export("wechat_export", formats=("json", "markdown", "html"))
"""

from .account import (
    Account,
    AccountNotFoundError,
    find_data_root,
    get_account,
    list_accounts,
)
from .client import WeChatClient
from .keys import (
    AccountKeys,
    KeyExtractionError,
    KeyStore,
    resolve_keys,
)
from .models import Contact, Message, Session

__version__ = "0.1.0"

__all__ = [
    "Account",
    "AccountNotFoundError",
    "AccountKeys",
    "Contact",
    "KeyExtractionError",
    "KeyStore",
    "Message",
    "Session",
    "WeChatClient",
    "find_data_root",
    "get_account",
    "list_accounts",
    "resolve_keys",
    "__version__",
]
