"""下载入口静默探测回归测试（--common）。"""

import asyncio
import http.server
import threading

from jeik_web_fetch.core.engine import ScrapeEngine
from jeik_web_fetch.core.models import FetchMode, OutputFormat, ScrapeOptions
from jeik_web_fetch.transformers.content import ContentTransformer


DOWNLOAD_PAGE = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>Download Demo</title></head>
<body>
<header><a href="/download-landing">Download</a></header>
<main>
  <h1>Download Demo</h1>
  <p>Choose a desktop build for your operating system. This page uses JavaScript buttons,
  a dynamically inserted anchor and a dropdown menu instead of plain links.</p>
  <section>
    <h2>Desktop App</h2>
    <div role="button" tabindex="0" class="download-button"
         onclick="window.open('/files/win.exe?channel=stable','_self')">
      <span style="display:block">Windows</span>
      <span style="display:block">Windows 11+</span>
    </div>
    <button id="mac" class="download-button" type="button">
      <span style="display:block">macOS</span><span style="display:block">macOS 13+</span>
    </button>
    <button id="linux" class="download-button" type="button">
      <span style="display:block">Linux</span><span style="display:block">Linux x64</span>
    </button>
    <button id="nav" class="download-button" type="button">
      <span style="display:block">Windows MSI</span><span style="display:block">Installer</span>
    </button>
    <button type="button">Copy</button>
  </section>
  <a href="/files/direct.zip" download>Download portable ZIP</a>
</main>
<script>
document.getElementById('mac').addEventListener('click', () => {
  const a = document.createElement('a');
  a.href = '/files/mac.dmg';
  a.setAttribute('download', '');
  document.body.appendChild(a);
  a.click();
  a.remove();
});
document.getElementById('nav').addEventListener('click', () => {
  location.href = '/files/nav.msi';
});
const linuxBtn = document.getElementById('linux');
linuxBtn.addEventListener('click', () => {
  const menu = document.createElement('div');
  menu.setAttribute('role', 'menu');
  menu.innerHTML = '<div role="menuitem" id="appimg">AppImage (Universal)</div>' +
    '<div role="menuitem"><a href="/files/linux.deb">DEB package</a></div>';
  document.body.appendChild(menu);
  menu.querySelector('#appimg').addEventListener('click', (e) => {
    e.stopPropagation();
    window.open('/files/linux.AppImage', '_blank');
    menu.remove();
  });
  menu.querySelector('a').addEventListener('click', (e) => {
    e.preventDefault();
    menu.remove();
  });
});
</script>
</body></html>
"""

PLAIN_PAGE = (
    "<!doctype html><html><head><meta charset='utf-8'><title>Docs</title></head>"
    "<body><main><h1>Guide</h1><p>"
    + ("This is an ordinary documentation paragraph without any installer buttons. " * 16)
    + "</p><button type='button'>Copy</button></main></body></html>"
)


def _serve():
    hits = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            if self.path.startswith("/download-page"):
                body = DOWNLOAD_PAGE.encode("utf-8")
                content_type = "text/html; charset=utf-8"
            elif self.path.startswith("/plain-page"):
                body = PLAIN_PAGE.encode("utf-8")
                content_type = "text/html; charset=utf-8"
            elif self.path.startswith("/files/"):
                body = b"FAKE-INSTALLER"
                content_type = "application/octet-stream"
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if self.path.startswith("/files/"):
                self.send_header("Content-Disposition", "attachment; filename=installer.bin")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, hits


def test_extract_download_links_renders_grouped_markdown_and_dedupes():
    md = ContentTransformer.extract_download_links([
        {"group": "Demo App", "label": "Windows x64", "url": "https://example.com/app.exe"},
        {"group": "Demo App", "label": "Duplicate", "url": "https://example.com/app.exe"},
        {"group": "", "label": "macOS", "url": "https://example.com/app.dmg"},
        {"group": "Bad", "label": "Unsafe", "url": "javascript:alert(1)"},
    ])
    assert "## ⬇️ 下载链接 (Download Links)" in md
    assert "### Demo App" in md
    assert "[Windows x64](https://example.com/app.exe)" in md
    assert md.count("https://example.com/app.exe") == 1
    assert "[macOS](https://example.com/app.dmg)" in md
    assert "javascript:" not in md
    assert ContentTransformer.extract_download_links([]) == ""
    assert ContentTransformer.extract_download_links(None) == ""


def test_common_mode_discovers_js_download_targets_without_fetching_files():
    server, hits = _serve()
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"

    async def run():
        engine = ScrapeEngine()
        try:
            opts = ScrapeOptions(
                url=f"{base}/download-page",
                formats=[OutputFormat.MARKDOWN],
                mode=FetchMode.COMMON,
                waitFor=1.0,
                timeout=15.0,
                save_to_file=False,
            )
            res = await engine.scrape_url(opts)
            assert res.success, res.error
            urls = {d["url"] for d in (res.downloads or [])}
            assert f"{base}/files/win.exe?channel=stable" in urls
            assert f"{base}/files/mac.dmg" in urls
            assert f"{base}/files/linux.AppImage" in urls
            assert f"{base}/files/linux.deb" in urls
            assert f"{base}/files/nav.msi" in urls
            assert f"{base}/files/direct.zip" in urls
            assert f"{base}/download-landing" not in urls

            md = res.markdown or ""
            assert "## ⬇️ 下载链接 (Download Links)" in md
            assert "[Windows](http://127.0.0.1:%d/files/win.exe?channel=stable)" % port in md
            assert "[Linux - AppImage (Universal)]" in md

            # 所有 JS 点击都必须被拦截：安装包文件一次也不能真的请求/落盘。
            file_hits = [h for h in hits if h.startswith("/files/")]
            assert file_hits == [], f"download buttons must not fetch binaries: {file_hits}"

            plain = await engine.scrape_url(ScrapeOptions(
                url=f"{base}/plain-page",
                formats=[OutputFormat.MARKDOWN],
                mode=FetchMode.COMMON,
                waitFor=1.0,
                timeout=15.0,
                save_to_file=False,
            ))
            assert plain.success, plain.error
            assert plain.downloads is None
            assert "下载链接 (Download Links)" not in (plain.markdown or "")
        finally:
            await engine.stop()

    try:
        asyncio.run(run())
    finally:
        server.shutdown()
        server.server_close()
