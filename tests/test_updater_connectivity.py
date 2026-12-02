"""更新器连通性回归测试。

`check_remote_version()` 过去把所有异常吞成 `return None, None`，用户只能看到一句
"Could not reach GitHub releases"，无法区分 TLS 证书、DNS、代理还是限流。这里锁定：

1. 失败必须把真实原因写进 `AutoUpdater.last_error`；
2. 限流/404 不重试，瞬时错误按次数重试；
3. API 被限流时能退到不依赖 API 的 releases 页面通道；
4. 支持 GITHUB_TOKEN/GH_TOKEN 抬高限额；
5. `jeik upgrade` 失败时把原因打到 stderr。
"""

import json
import ssl
import urllib.error
from pathlib import Path

from jeik_web_fetch.core import updater as updater_mod
from jeik_web_fetch.core.updater import AutoUpdater


class _FakeResponse:
    def __init__(self, payload, status=200):
        self.status = status
        self._payload = payload

    def read(self):
        return json.dumps(self._payload).encode("utf-8")

    def geturl(self):
        return ""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _RedirectResponse(_FakeResponse):
    def __init__(self, final_url):
        super().__init__({}, 200)
        self._final_url = final_url

    def geturl(self):
        return self._final_url


RELEASE = {
    "tag_name": "v9.9.9",
    "assets": [
        {"name": "jeik-web-fetch-linux-x64", "browser_download_url": "https://example/linux-x64"},
        {"name": "jeik-web-fetch-windows-x64.exe", "browser_download_url": "https://example/win-x64.exe"},
        {"name": "jeik-web-fetch-windows-arm64.exe", "browser_download_url": "https://example/win-arm64.exe"},
    ],
}


def _disable_fallback(monkeypatch):
    """把「不经过 API 的兜底通道」关掉，便于断言 API 分支的行为。"""
    monkeypatch.setattr(
        AutoUpdater,
        "_check_via_release_page",
        classmethod(lambda cls: (None, None, "disabled")),
    )


def test_tls_failure_reports_real_reason(monkeypatch):
    monkeypatch.setattr(updater_mod, "GITHUB_API_RETRIES", 1)
    _disable_fallback(monkeypatch)

    def boom(*args, **kwargs):
        raise ssl.SSLCertVerificationError("certificate verify failed")

    monkeypatch.setattr(updater_mod.urllib.request, "urlopen", boom)

    assert AutoUpdater.check_remote_version() == (None, None)
    assert AutoUpdater.last_error
    assert "SSLCertVerificationError" in AutoUpdater.last_error


def test_http_error_is_not_retried(monkeypatch):
    _disable_fallback(monkeypatch)
    calls = []

    def boom(*args, **kwargs):
        calls.append(1)
        raise urllib.error.HTTPError("https://api.github.com", 404, "Not Found", {}, None)

    monkeypatch.setattr(updater_mod.urllib.request, "urlopen", boom)

    assert AutoUpdater.check_remote_version() == (None, None)
    assert len(calls) == 1, "404/429 不应重试"
    assert "404" in (AutoUpdater.last_error or "")


def test_transient_failure_is_retried_then_succeeds(monkeypatch):
    monkeypatch.setattr(updater_mod.time, "sleep", lambda *_: None)
    calls = []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) < 3:
            raise TimeoutError("timed out")
        return _FakeResponse(RELEASE)

    monkeypatch.setattr(updater_mod.urllib.request, "urlopen", flaky)

    version, url = AutoUpdater.check_remote_version()

    assert version == "9.9.9"
    assert url is not None
    assert len(calls) == 3
    assert AutoUpdater.last_error is None


def test_release_without_platform_asset_still_returns_version(monkeypatch):
    payload = {"tag_name": "v9.9.9", "assets": []}
    monkeypatch.setattr(
        updater_mod.urllib.request, "urlopen", lambda *a, **k: _FakeResponse(payload)
    )

    assert AutoUpdater.check_remote_version() == ("9.9.9", None)


def test_rate_limited_api_falls_back_to_release_page(monkeypatch):
    """真实场景：Windows 机器上 API 返回 403（匿名限流耗尽）。"""

    def fake_urlopen(request, *args, **kwargs):
        url = getattr(request, "full_url", str(request))
        if "api.github.com" in url:
            raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)
        return _RedirectResponse("https://github.com/jeikl/Jeik-Web-Fetch/releases/tag/v1.2.5")

    monkeypatch.setattr(updater_mod.urllib.request, "urlopen", fake_urlopen)

    version, asset = AutoUpdater.check_remote_version()

    assert version == "1.2.5"
    assert asset and "/releases/latest/download/" in asset
    assert AutoUpdater.last_error is None, "兜底成功时不应留下错误"


def test_rate_limit_reason_mentions_reset_time(monkeypatch):
    _disable_fallback(monkeypatch)
    headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1793436930"}

    def boom(*args, **kwargs):
        raise urllib.error.HTTPError("https://api.github.com", 403, "Forbidden", headers, None)

    monkeypatch.setattr(updater_mod.urllib.request, "urlopen", boom)

    assert AutoUpdater.check_remote_version() == (None, None)
    assert "rate limit exhausted" in (AutoUpdater.last_error or "")


def test_token_header_is_sent_when_configured(monkeypatch):
    seen = {}

    def fake(request, *args, **kwargs):
        seen.update({k.lower(): v for k, v in request.header_items()})
        return _FakeResponse({"tag_name": "v2.0.0", "assets": []})

    monkeypatch.setenv("GITHUB_TOKEN", "ghp_example")
    monkeypatch.setattr(updater_mod.urllib.request, "urlopen", fake)

    AutoUpdater.check_remote_version()

    assert seen.get("authorization") == "Bearer ghp_example"


def test_pick_asset_prefers_matching_arch():
    assets = [
        {"name": "jeik-web-fetch-windows-arm64.exe", "browser_download_url": "arm"},
        {"name": "jeik-web-fetch-windows-x64.exe", "browser_download_url": "x64"},
        {"name": "jeik-web-fetch-linux-x64", "browser_download_url": "linux-x64"},
        {"name": "jeik-web-fetch-linux-arm64", "browser_download_url": "linux-arm64"},
        {"name": "jeik-web-fetch-darwin-arm64", "browser_download_url": "darwin-arm64"},
    ]

    assert AutoUpdater._pick_asset(assets, "win32", "x64") == "x64"
    assert AutoUpdater._pick_asset(assets, "win32", "arm64") == "arm"
    assert AutoUpdater._pick_asset(assets, "linux", "x64") == "linux-x64"
    assert AutoUpdater._pick_asset(assets, "linux", "arm64") == "linux-arm64"
    assert AutoUpdater._pick_asset(assets, "darwin", "arm64") == "darwin-arm64"
    # 未知架构时仍要能落到一个本平台包上
    assert AutoUpdater._pick_asset(assets, "win32", "i386") is not None


def test_upgrade_prints_actionable_reason(monkeypatch, capsys):
    monkeypatch.setattr(
        AutoUpdater, "check_remote_version", classmethod(lambda cls: (None, None))
    )
    AutoUpdater.last_error = "URLError: [Errno -3] Temporary failure in name resolution"

    assert AutoUpdater().perform_upgrade_and_restart(direct_cli=True) is False

    err = capsys.readouterr().err
    assert "Reason" in err
    assert "Temporary failure in name resolution" in err
    assert "HTTPS_PROXY" in err, "应提示代理用法"


def test_windows_installer_never_writes_the_running_exe():
    """回归：Windows 会锁住正在运行的 exe，直接 OutFile 到目标必然失败。"""
    script = (Path(__file__).resolve().parents[1] / "scripts" / "install.ps1").read_text(
        encoding="utf-8"
    )

    assert "-OutFile $TargetExe" not in script, "不能直接覆盖正在运行的 jeik.exe"
    assert "$StagedExe" in script, "应先下载到临时文件"
    assert "Rename-Item" in script, "应通过重命名腾出被占用的目标文件"
    # PowerShell 5.1 的 Move-Item -Force 不能覆盖已存在文件：备份名必须唯一
    assert "jeik.exe.old-" in script, "备份名必须带唯一后缀，否则重命名会撞名失败"
    assert "move /Y" in script, "保留「退出后替换」的兜底路径"
    assert "$swapped" in script, "线程任一步都要显式校验结果"


def test_current_version_comes_from_the_package():
    """历史 BUG：`from . import __version__` 在 core 包里永远失败 → 兜底 1.0.0。"""
    from jeik_web_fetch import __version__

    assert AutoUpdater.get_current_version() == __version__.lstrip("v")
    assert AutoUpdater.get_current_version() != "1.0.0"


def test_background_updater_attempts_each_version_once():
    """同一远端版本只尝试一次，避免版本探测异常时每 10 分钟重装一遍。"""
    updater = AutoUpdater()

    assert updater._should_auto_upgrade("1.3.0", "1.2.2") is True
    updater._last_attempted_version = "1.3.0"
    assert updater._should_auto_upgrade("1.3.0", "1.2.2") is False
    assert updater._should_auto_upgrade("1.3.1", "1.2.2") is True
    assert updater._should_auto_upgrade(None, "1.2.2") is False


def test_install_ps1_has_no_utf8_bom_and_uses_literal_herestring():
    """PowerShell 5.1 的 irm | iex 会因 UTF-8 BOM 把 param() 判为语法错误，且双引号 here-string 会把 `b 转义成退格符。"""
    ps1_path = Path(__file__).resolve().parents[1] / "scripts" / "install.ps1"
    raw = ps1_path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), "scripts/install.ps1 不能带 UTF-8 BOM"
    text = raw.decode("utf-8")
    assert "$SkillContent = @'" in text
    assert "```bash" in text


def test_upgrade_auto_reinstalls_missing_cli_and_repairs_skill(tmp_path, monkeypatch):
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

    # 预先写入一个损坏的 SKILL.md（含退格符）且本地 CLI 不存在
    skill_dir = fake_home / ".agents" / "skills" / "jeik-web-fetch"
    skill_dir.mkdir(parents=True)
    skill_file = skill_dir / "SKILL.md"
    skill_file.write_text("` ash\njeik fetch\n", encoding="utf-8")

    monkeypatch.setattr(
        AutoUpdater,
        "check_remote_version",
        classmethod(lambda cls: ("1.4.1", "https://example/jeik.exe")),
    )
    monkeypatch.setattr(
        AutoUpdater,
        "get_current_version",
        classmethod(lambda cls: "1.4.1"),
    )

    # 模拟在线安装脚本失败，触发内置直链自愈重装
    class _FailProc:
        returncode = 1
        stderr = "script failed"
        stdout = ""

    monkeypatch.setattr(updater_mod.subprocess, "run", lambda *a, **k: _FailProc())

    class _BinResp:
        status = 200
        def read(self):
            return b"FAKE-BINARY"
        def __enter__(self):
            return self
        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(updater_mod.urllib.request, "urlopen", lambda *a, **k: _BinResp())
    path_calls = []
    monkeypatch.setattr(
        AutoUpdater,
        "_ensure_windows_user_path",
        classmethod(lambda cls, bin_dir: path_calls.append(bin_dir)),
    )

    assert AutoUpdater().perform_upgrade_and_restart(direct_cli=True) is True
    assert AutoUpdater.canonical_cli_exists() is True
    assert path_calls == [str((fake_home / ".jeik" / "bin").resolve())]
    repaired_skill = skill_file.read_text(encoding="utf-8")
    assert "```bash" in repaired_skill
    assert "\x08" not in repaired_skill and "` ash" not in repaired_skill
