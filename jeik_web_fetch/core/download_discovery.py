"""浏览器端下载入口探测。

很多下载页的按钮是 ``<button>`` / ``role=button``，点击后才通过 ``window.open``、
动态 ``<a download>.click()`` 或下拉菜单生成真正的安装包地址，DOM 里没有现成的
``href``。这里提供一段在 --common / --complex 浏览器会话末尾执行的 JS 探针：

* 只扫描可见且明确带有下载/安装/平台语义的控件，普通页面不会产生任何点击；
* 临时接管 ``window.open``、锚点点击和 Navigation API，记录目标 URL 并阻止真实跳转；
* 对下拉菜单先读取菜单项上的直链，没有真实 href 的菜单项才触发点击以捕获 JS 目标；
* 外层同时通过 CDP 禁止真实下载落盘，所有点击都有总时长与数量上限。
"""

from typing import Any, Dict, List, Optional
from urllib.parse import urljoin, urlparse

MAX_DOWNLOAD_ENTRIES = 80


DISCOVER_DOWNLOADS_JS = r"""
(async () => {
  const MAX_CANDIDATES = 18;
  const MAX_MENU_ITEMS = 12;
  const MAX_TOTAL_MS = 7000;
  const startedAt = Date.now();

  const results = [];
  const seen = new Map();
  let routeDrift = false;
  let discoveryActive = false;
  let captureLabel = "";
  let captureGroup = "";

  const clean = (value) => String(value == null ? "" : value).replace(/\s+/g, " ").trim();
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const withinBudget = () => Date.now() - startedAt < MAX_TOTAL_MS;

  const toHttpUrl = (raw) => {
    let value = String(raw == null ? "" : raw).trim();
    if (!value || value === "#" || /^(?:javascript:|mailto:|tel:|data:|blob:|about:)/i.test(value)) return "";
    try {
      const parsed = new URL(value, location.href);
      if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return "";
      return parsed.href;
    } catch (e) {
      return "";
    }
  };

  const DOWNLOAD_FILE_RE = /\.(?:exe|msi|msix|dmg|pkg|deb|rpm|appimage|apk|ipa|aab|zip|7z|rar|tar|tgz|bz2|xz|gz|bin|run)(?:$|[?#])/i;
  const looksLikeDownloadUrl = (url) => DOWNLOAD_FILE_RE.test(String(url || ""));

  const PLATFORM_RE = /(windows|win\s*(?:7|8|10|11|x64|64|arm)|macos|mac\s*os|mac\b|apple|darwin|linux|ubuntu|debian|fedora|centos|rpm|\.deb|appimage|android|ios|iphone|ipad|harmonyos|鸿蒙|统信|麒麟|loongarch|arm64|aarch64|x64|x86_64|amd64|intel|apple\s*silicon|芯片|操作系统)/i;
  const DOWNLOAD_RE = /(download|下载|安装包|安装程序|installer|setup\s*exe|获取\s*(?:app|客户端|软件|安装包)|立即(?:下载|安装)|free\s*download|get\s+(?:the\s+app|app))/i;
  const ACTION_RE = /(download|下载|install|安装|获取|get\b|try\b|试用|立即|使用|开始)/i;
  const GENERIC_PRIMARY_RE = /^(?:download|downloads|下载|立即下载|立即安装|install|安装|获取)$/i;
  const NOISE_RE = /(copy|copied|复制|已复制|close|关闭|cancel|取消|search|搜索|menu|菜单|share|分享|login|log\s*in|sign\s*in|登录|注册|sign\s*up|pricing|价格|buy|购买|subscribe|订阅|feedback|反馈|theme|主题|back\s*to\s*top|返回顶部)/i;
  const GENERIC_HEADING_RE = /^(?:下载|download|downloads|立即使用|other\s+ways\s+to\s+use|其他使用方式|数字员工|ai\s+employees)$/i;
  const CHROME_SELECTOR = "pre, code, nav, header, footer, aside, [role='navigation'], [role='banner'], [role='contentinfo'], [role='dialog'], [role='alertdialog'], [aria-modal='true']";

  const isVisible = (el) => {
    if (!el || !el.getBoundingClientRect) return false;
    try {
      const rect = el.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return false;
      const style = getComputedStyle(el);
      if (style.display === "none" || style.visibility === "hidden" || style.visibility === "collapse") return false;
      if (parseFloat(style.opacity || "1") === 0) return false;
      return true;
    } catch (e) {
      return false;
    }
  };

  const attrProbe = (el) => {
    const pieces = [];
    for (const name of ["class", "id", "role", "aria-label", "title", "data-testid", "data-test", "data-test-id", "name", "value"]) {
      const v = el.getAttribute ? el.getAttribute(name) : "";
      if (v) pieces.push(v);
    }
    let parent = el.parentElement;
    for (let depth = 0; parent && depth < 2; depth++, parent = parent.parentElement) {
      const cls = clean(parent.className);
      const pid = parent.id || "";
      if (cls) pieces.push(cls);
      if (pid) pieces.push(pid);
    }
    return clean(pieces.join(" "));
  };

  const getGroup = (el) => {
    let cur = el.parentElement;
    for (let depth = 0; cur && depth < 8 && cur !== document.body && cur !== document.documentElement; depth++, cur = cur.parentElement) {
      for (const h of Array.from(cur.querySelectorAll("h2, h3, h4, h5"))) {
        if (h.contains(el)) continue;
        const text = clean(h.innerText || h.textContent || "");
        if (text && text.length <= 80 && !GENERIC_HEADING_RE.test(text)) return text;
      }
    }
    const h1 = document.querySelector("h1");
    const pageTitle = h1 ? clean(h1.innerText || h1.textContent || "") : "";
    return pageTitle && pageTitle.length <= 80 && !GENERIC_HEADING_RE.test(pageTitle) ? pageTitle : "";
  };

  const getPrimaryLabel = (el) => {
    const aria = clean(el.getAttribute ? (el.getAttribute("aria-label") || el.getAttribute("title") || "") : "");
    const rawLines = String(el.innerText || el.textContent || "").split(/\r?\n/).map(clean).filter(Boolean);
    let inner = "";
    if (rawLines.length) {
      inner = rawLines[0];
      if (GENERIC_PRIMARY_RE.test(inner) && rawLines.length > 1) {
        const second = rawLines[1];
        if (second && second.length <= 30 && !GENERIC_PRIMARY_RE.test(second)) inner = inner + " " + second;
      }
    }
    let label = inner;
    if (aria && (!label || aria.length > label.length)) label = aria;
    if (!label && el.tagName === "INPUT") label = clean(el.value || "");
    if (!label) label = clean(el.innerText || el.textContent || "");
    return clean(label).slice(0, 100);
  };

  const pushResult = (label, rawUrl, group, kind) => {
    const url = toHttpUrl(rawUrl);
    if (!url) return;
    if (url.split("#")[0] === location.href.split("#")[0] && !looksLikeDownloadUrl(url)) return;
    const existing = seen.get(url);
    const cleanLabel = clean(label).slice(0, 120) || "Download";
    const cleanGroup = clean(group).slice(0, 100);
    if (existing) {
      if (!existing.label && cleanLabel) existing.label = cleanLabel;
      if (!existing.group && cleanGroup) existing.group = cleanGroup;
      return;
    }
    const entry = { label: cleanLabel, url, group: cleanGroup, kind: kind || "download" };
    seen.set(url, entry);
    results.push(entry);
  };

  // 1. 先收集 DOM 中已有的直链（<a download> 或安装包扩展名），无需任何点击。
  for (const a of Array.from(document.querySelectorAll("a[href]"))) {
    if (a.closest(CHROME_SELECTOR)) continue;
    const rawHref = a.getAttribute("href") || "";
    if (!rawHref || rawHref === "#" || /^javascript:/i.test(rawHref)) continue;
    const full = toHttpUrl(rawHref);
    if (!full) continue;
    if (!a.hasAttribute("download") && !looksLikeDownloadUrl(full)) continue;
    pushResult(getPrimaryLabel(a) || "Download", full, getGroup(a), "anchor");
  }

  // 2. 收集可能需要点击才能拿到地址的下载控件。
  const selector = "button, [role='button'], a, input[type='button'], input[type='submit'], [class*='download' i], [id*='download' i], [class*='install' i], [id*='install' i]";
  const rawCandidates = [];
  for (const el of Array.from(document.querySelectorAll(selector))) {
    if (!isVisible(el)) continue;
    if (el.closest(CHROME_SELECTOR)) continue;
    if (el.closest("[disabled], [aria-disabled='true'], [inert]")) continue;

    const tag = el.tagName;
    const isAnchor = tag === "A";
    const href = isAnchor ? (el.getAttribute("href") || "") : "";
    const hasRealHref = isAnchor && href && href !== "#" && !/^javascript:/i.test(href);

    // 普通超链接已由原提取器处理；有直链的下载链接上面也已收集，避免点击导致跳转。
    if (hasRealHref) continue;

    const nativeInteractive = tag === "BUTTON" || tag === "INPUT" || el.getAttribute("role") === "button" || isAnchor;
    const rawText = clean(el.innerText || el.textContent || "");
    if (!nativeInteractive) {
      if (el.closest("button, [role='button'], a")) continue;
      if (el.querySelector("button, [role='button'], a")) continue;
      if (rawText.length < 2 || rawText.length > 80) continue;
      const style = getComputedStyle(el);
      const clickable = style.cursor === "pointer" || el.hasAttribute("onclick") || el.hasAttribute("tabindex");
      if (!clickable) continue;
    }
    if (rawText.length > 120) continue;

    const probe = clean(rawText + " " + attrProbe(el));
    const primary = getPrimaryLabel(el);
    if (!primary || NOISE_RE.test(primary)) continue;

    const hasDownloadHint = DOWNLOAD_RE.test(probe);
    const hasPlatformAction = PLATFORM_RE.test(probe) && ACTION_RE.test(probe);
    if (!hasDownloadHint && !hasPlatformAction) continue;

    rawCandidates.push({ el, label: primary, group: getGroup(el), strong: hasDownloadHint });
  }

  const uniqueEls = [];
  for (const cand of rawCandidates) {
    if (!uniqueEls.includes(cand.el)) uniqueEls.push(cand.el);
  }
  const candidates = rawCandidates
    .filter((cand) => !uniqueEls.some((other) => other !== cand.el && cand.el.contains(other)))
    .filter((cand, idx, arr) => arr.findIndex((c) => c.el === cand.el) === idx)
    .sort((a, b) => Number(b.strong) - Number(a.strong))
    .slice(0, MAX_CANDIDATES);

  if (!candidates.length) return results;

  // 3. 安装 URL 捕获钩子：任何点击都只记录目标，不真正打开新页或下载文件。
  const originalOpen = window.open;
  const originalAnchorClick = HTMLAnchorElement.prototype.click;
  let navHandler = null;

  const anchorCapture = (event) => {
    if (!discoveryActive) return;
    const target = event.target;
    const a = target && target.closest ? target.closest("a[href]") : null;
    if (!a) return;
    const rawHref = a.getAttribute("href") || "";
    if (!rawHref || rawHref === "#" || /^javascript:/i.test(rawHref)) return;
    const full = toHttpUrl(rawHref);
    if (!full) return;
    pushResult(captureLabel, full, captureGroup, "click");
    event.preventDefault();
  };

  const setCapture = (label, group) => {
    captureLabel = label || "Download";
    captureGroup = group || "";
  };

  const installHooks = () => {
    discoveryActive = true;
    document.addEventListener("click", anchorCapture, true);
    window.open = function () {
      if (discoveryActive) {
        const rawUrl = arguments.length ? arguments[0] : "";
        const full = toHttpUrl(rawUrl);
        if (full) {
          pushResult(captureLabel, full, captureGroup, "click");
          return null;
        }
      }
      return originalOpen.apply(window, arguments);
    };
    HTMLAnchorElement.prototype.click = function () {
      if (discoveryActive) {
        const rawHref = this.getAttribute("href") || this.href || "";
        const full = toHttpUrl(rawHref);
        if (full) {
          pushResult(captureLabel, full, captureGroup, "click");
          return;
        }
      }
      return originalAnchorClick.apply(this, arguments);
    };
    if (window.navigation && typeof window.navigation.addEventListener === "function") {
      navHandler = (event) => {
        if (!discoveryActive) return;
        const dest = event && event.destination && event.destination.url;
        const full = toHttpUrl(dest);
        if (!full) return;
        if (event.hashChange && full.split("#")[0] === location.href.split("#")[0]) return;
        pushResult(captureLabel, full, captureGroup, "navigation");
        try {
          if (event.cancelable) event.preventDefault();
        } catch (e) {}
      };
      try {
        window.navigation.addEventListener("navigate", navHandler);
      } catch (e) {
        navHandler = null;
      }
    }
  };

  const removeHooks = () => {
    discoveryActive = false;
    document.removeEventListener("click", anchorCapture, true);
    try { window.open = originalOpen; } catch (e) {}
    try { HTMLAnchorElement.prototype.click = originalAnchorClick; } catch (e) {}
    if (navHandler) {
      try { window.navigation.removeEventListener("navigate", navHandler); } catch (e) {}
    }
  };

  const fireClick = (el) => {
    if (!el || routeDrift) return;
    try {
      const rect = el.getBoundingClientRect();
      const opts = {
        bubbles: true,
        cancelable: true,
        view: window,
        clientX: rect.left + Math.max(1, rect.width / 2),
        clientY: rect.top + Math.max(1, rect.height / 2),
        button: 0
      };
      el.dispatchEvent(new MouseEvent("mousedown", opts));
      el.dispatchEvent(new MouseEvent("mouseup", opts));
      el.dispatchEvent(new MouseEvent("click", opts));
    } catch (e) {}
  };

  const recoverRoute = async (beforeHref) => {
    if (location.href === beforeHref) return true;
    if (location.href.split("#")[0] === beforeHref.split("#")[0]) return true;
    for (let i = 0; i < 2 && location.href !== beforeHref; i++) {
      try { history.back(); } catch (e) {}
      await sleep(350);
    }
    if (location.href === beforeHref) return true;
    routeDrift = true;
    return false;
  };

  const POPUP_SELECTOR = [
    "[role='menu']",
    "[role='listbox']",
    "[role='tree']",
    "[class*='dropdownmenu' i]",
    "[class*='dropdown-menu' i]",
    "[class*='dropdown-content' i]",
    "[class*='menucontent' i]",
    "[class*='menu-content' i]",
    "[class*='popover' i]",
    "[data-radix-popper-content-wrapper]",
    ".ant-dropdown",
    ".ant-select-dropdown",
    ".next-overlay-wrapper"
  ].join(", ");

  const getPopups = (trigger) => {
    const found = [];
    for (const el of Array.from(document.querySelectorAll(POPUP_SELECTOR))) {
      if (!isVisible(el)) continue;
      if (trigger && (el.contains(trigger) || trigger.contains(el))) continue;
      const txt = clean(el.innerText || el.textContent || "");
      if (!txt || txt.length > 1600) continue;
      const actions = el.querySelectorAll("a, button, [role='menuitem'], [role='option'], [role='radio'], li, [tabindex]");
      if (actions.length === 0 || actions.length > 45) continue;
      if (!found.includes(el)) found.push(el);
    }
    return found.filter((el) => !found.some((other) => other !== el && el.contains(other)));
  };

  const collectMenuItems = (popup) => {
    const semanticSelector = "a, button, [role='menuitem'], [role='option'], [role='radio'], [role='treeitem']";
    const raw = Array.from(popup.querySelectorAll(semanticSelector + ", li, [tabindex]"));
    const items = [];
    for (const el of raw) {
      if (!isVisible(el)) continue;
      if (el.closest("[disabled], [aria-disabled='true']")) continue;
      const text = clean(el.innerText || el.textContent || "");
      if (!text || text.length > 100) continue;
      const semantic = el.matches(semanticSelector);
      if (!semantic) {
        const hasNestedAction = Array.from(el.querySelectorAll(semanticSelector)).some((child) => clean(child.innerText || child.textContent || "").length > 0);
        if (hasNestedAction) continue;
      }
      const roleParent = el.parentElement ? el.closest("[role='menuitem'], [role='option'], [role='radio'], [role='treeitem']") : null;
      if (roleParent && roleParent !== el && popup.contains(roleParent)) continue;
      const hrefEl = el.matches("a[href]") ? el : el.querySelector("a[href]");
      const label = getPrimaryLabel(el);
      if (!label) continue;
      if (!items.some((it) => it.el === el)) items.push({ el, label, hrefEl });
    }
    return items.slice(0, MAX_MENU_ITEMS);
  };

  const closePopups = async (trigger, beforePopups) => {
    let open = getPopups(trigger).filter((p) => !beforePopups.includes(p));
    if (!open.length) return;
    // 优先通过再次点击触发器关闭菜单；部分组件沿用 click 切换开关语义。
    if (trigger && isVisible(trigger)) {
      fireClick(trigger);
      await sleep(70);
    }
    open = getPopups(trigger).filter((p) => !beforePopups.includes(p));
    if (open.length) {
      try {
        document.body.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true }));
        document.body.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
      } catch (e) {}
      try {
        document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", code: "Escape", bubbles: true }));
      } catch (e) {}
      await sleep(60);
    }
  };

  const combineLabel = (triggerLabel, itemLabel) => {
    const t = clean(triggerLabel);
    const it = clean(itemLabel);
    if (!t) return it;
    if (!it) return t;
    if (it.toLowerCase().includes(t.toLowerCase())) return it;
    return t + " - " + it;
  };

  installHooks();
  try {
    for (const cand of candidates) {
      if (!withinBudget() || routeDrift) break;
      const beforeHref = location.href;
      const beforePopups = getPopups(null);
      const resultCountBefore = results.length;
      setCapture(cand.label, cand.group);

      fireClick(cand.el);
      await sleep(90);
      if (!(await recoverRoute(beforeHref))) break;

      let popups = getPopups(cand.el).filter((p) => !beforePopups.includes(p));
      if (!popups.length && results.length === resultCountBefore) {
        // 给异步获取清单后再 window.open 的按钮一点等待时间；同步展开菜单的控件不会走这里。
        await sleep(180);
        if (!(await recoverRoute(beforeHref))) break;
        popups = getPopups(cand.el).filter((p) => !beforePopups.includes(p));
      }

      if (popups.length) {
        for (const popup of popups.slice(0, 3)) {
          if (!withinBudget() || routeDrift) break;
          const menuItems = collectMenuItems(popup);
          for (const item of menuItems) {
            if (!withinBudget() || routeDrift) break;
            const combined = combineLabel(cand.label, item.label);
            const hrefEl = item.hrefEl;
            const rawHref = hrefEl ? (hrefEl.getAttribute("href") || hrefEl.href || "") : (item.el.getAttribute ? (item.el.getAttribute("href") || "") : "");
            if (rawHref && rawHref !== "#" && !/^javascript:/i.test(rawHref)) {
              const full = toHttpUrl(rawHref);
              if (full) {
                pushResult(combined, full, cand.group, "menu");
                continue;
              }
            }
            const itemBeforeHref = location.href;
            setCapture(combined, cand.group);
            fireClick(item.el);
            await sleep(65);
            if (!(await recoverRoute(itemBeforeHref))) break;
          }
        }
        await closePopups(cand.el, beforePopups);
        if (!(await recoverRoute(beforeHref))) break;
      }
    }
  } finally {
    removeHooks();
  }

  return results;
})()
"""


def sanitize_download_entries(entries: Any, base_url: Optional[str] = None) -> List[Dict[str, str]]:
    """Normalize browser-probed download entries and drop unsafe/duplicate URLs."""
    if not isinstance(entries, list):
        return []
    out: List[Dict[str, str]] = []
    seen = set()
    for item in entries:
        if not isinstance(item, dict):
            continue
        raw_url = str(item.get("url") or "").strip()
        if not raw_url:
            continue
        if raw_url.startswith(("http://", "https://")):
            url = raw_url
        elif base_url and not raw_url.startswith(("javascript:", "data:", "blob:", "mailto:", "tel:")):
            url = urljoin(base_url, raw_url)
        else:
            continue
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            continue
        if url in seen:
            continue
        seen.add(url)
        out.append({
            "label": str(item.get("label") or "Download").strip()[:120] or "Download",
            "url": url,
            "group": str(item.get("group") or "").strip()[:100],
            "kind": str(item.get("kind") or "download").strip()[:24],
        })
        if len(out) >= MAX_DOWNLOAD_ENTRIES:
            break
    return out
