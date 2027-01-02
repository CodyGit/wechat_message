"""可选的离线查看器测试。需要 Playwright 和 Chromium，全部数据为虚构。"""

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from shutil import which
from threading import Thread

import pytest

from wechat_message.export.html import write_index, write_messages


def test_large_chat_paging_and_search(tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    sessions = []
    for name, count in [("long_chat", 10001), ("short_chat", 1)]:
        sessions.append({"username": name, "key": name, "message_count": count})
        messages = [
            {"type": "text", "content": f"记录 {i}" + (" 匹配" if i % 2 else ""),
             "sender": "demo", "timestamp": 1700000000 + i}
            for i in range(1, count + 1)
        ]
        write_messages(tmp_path, {"key": name, "username": name, "messages": messages})
    write_index(tmp_path, {"self": {}, "account": {}, "contacts": {}, "sessions": sessions})
    handler = partial(SimpleHTTPRequestHandler, directory=str(tmp_path))
    with pw.sync_playwright() as playwright:
        executable = which("chromium") or playwright.chromium.executable_path
        if not Path(executable).exists():
            pytest.skip("未安装 Chromium")
        browser = playwright.chromium.launch(executable_path=executable)
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                page = browser.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(f"http://127.0.0.1:{server.server_port}/")
                chats = page.locator(".session-item")
                rows = page.locator(".bubble")
                search = page.locator("#message-search")
                chats.first.click()
                pw.expect(rows).to_have_count(200)
                pw.expect(rows.last).to_have_text("记录 10001 匹配")
                pw.expect(page.locator("#newer")).to_be_disabled()
                page.locator("#older").click()
                pw.expect(rows.last).to_have_text("记录 9801 匹配")
                page.locator("#newer").click()
                pw.expect(rows.first).to_have_text("记录 9802")
                search.fill("记录 1 匹配")
                pw.expect(rows).to_have_count(1)
                pw.expect(rows.first).to_have_text("记录 1 匹配")
                pw.expect(page.locator("#message-pager")).to_be_hidden()
                search.fill("匹配")
                pw.expect(page.locator("#message-range")).to_have_text("4802–5001 / 5001")
                pw.expect(rows).to_have_count(200)
                search.fill("不存在的文本")
                pw.expect(page.locator("#message-list")).to_have_text("没有匹配的消息")
                search.fill("记录")
                chats.last.click()
                pw.expect(rows).to_have_count(1)
                pw.expect(search).to_have_value("")
                chats.first.click()
                pw.expect(rows).to_have_count(200)
                assert page.evaluate("Object.keys(window.__WM_MESSAGES)") == []
                assert not errors
            finally:
                browser.close()
                server.shutdown()
                thread.join()
