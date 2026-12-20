import re
import json
from typing import List, Dict, Tuple, Any, Optional
from bs4 import BeautifulSoup, NavigableString, Tag
from ..core.models import OutputFormat

from urllib.parse import urljoin


# 逐行渲染的代码高亮容器（Prism / Shiki / Docusaurus / Expressive Code / 自研组件）：
# 每一行是一个元素、行与行之间没有换行文本节点，get_text() 会拼成一整行。
_CODE_LINE_CLASS_HINTS = (
    "token-line", "code-line", "codeline", "codeblock-line", "code-block-line",
    "shiki-line", "line-content", "highlight-line", "prism-line", "ec-line", "cm-line",
)
_LINE_IGNORE_HINTS = ("number", "gutter", "lineno", "line-no", "absolute")
_CODE_NOISE_HINTS = (
    "lineno", "line-no", "line-number", "gutter", "copy-button", "copy-labels", "toolbar",
)
_BLOCK_DISPLAY_TAGS = frozenset({
    "div", "p", "section", "article", "li", "dt", "dd", "details", "summary",
    "blockquote", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "table", "ul", "ol",
})
_INLINE_TAGS = frozenset({
    "strong", "b", "em", "i", "code", "span", "a", "small", "label", "kbd", "mark", "abbr",
})
_NO_SPACE_BEFORE_CHARS = set(",.;:!?)]}>、。，；：！？）】》」』/")
_NO_SPACE_AFTER_CHARS = set("([{\"'（【《「『/")

_LANGUAGE_ALIASES = {
    "py": "python", "python3": "python",
    "rs": "rust",
    "js": "javascript", "nodejs": "javascript", "node.js": "javascript",
    "ts": "typescript",
    "sh": "bash", "shell": "bash", "zsh": "bash", "curl": "bash",
    "yml": "yaml",
    "c#": "csharp", "cs": "csharp",
    "c++": "cpp", "cc": "cpp", "cxx": "cpp",
    "golang": "go",
    "md": "markdown",
    "plaintext": "text", "txt": "text",
}
_NON_LANGUAGE_TOKENS = frozenset({
    "null", "none", "undefined", "nohighlight", "expandable", "copy",
    "nocopy", "nowrap", "showlinenumbers", "linenos", "theme", "title",
})
_FENCE_OPEN_RE = re.compile(r"^([ \t]*)(`{3,}|~{3,})(.*)$")
_RAW_HTML_DOC_RE = re.compile(r"^\s*(?:<!doctype\s+html|<html\b)", re.I)


def normalize_language_name(raw: Optional[str]) -> str:
    """Normalize a code language identifier or symbol alias without hardcoding a closed allowlist."""
    token = (raw or "").strip().lower()
    if not token or token in _NON_LANGUAGE_TOKENS:
        return ""
    if token in _LANGUAGE_ALIASES:
        return _LANGUAGE_ALIASES[token]
    if re.fullmatch(r"[a-z0-9][a-z0-9_+#.-]*", token):
        return token
    return ""


def is_raw_text_response(content_type: Optional[str], url: str, body: str) -> bool:
    """Return True when HTTP response is raw Markdown or plain text (e.g. .md / llms.txt)."""
    if not body or _RAW_HTML_DOC_RE.match(body):
        return False
    media_type = (content_type or "").split(";", 1)[0].strip().lower()
    if media_type in ("text/markdown", "text/x-markdown", "text/plain"):
        return True
    path = url.split("?", 1)[0].split("#", 1)[0].lower()
    if path.endswith((".md", ".mdx", ".txt")) and media_type in ("", "application/octet-stream"):
        return True
    return False


def _strip_fence_attributes(info: str) -> str:
    """Strip balanced key={...} / key=\"...\" / key='...' expressions from a fence info string."""
    out: List[str] = []
    i = 0
    n = len(info)
    while i < n:
        # Match key={...} or key="..." or key='...'
        m = re.match(r"\s*[A-Za-z_][\w-]*\s*=", info[i:])
        if m:
            j = i + m.end()
            while j < n and info[j] in " \t":
                j += 1
            if j < n and info[j] == "{":
                depth = 0
                quote = ""
                escaped = False
                while j < n:
                    ch = info[j]
                    if escaped:
                        escaped = False
                    elif ch == "\\" and quote:
                        escaped = True
                    elif quote:
                        if ch == quote:
                            quote = ""
                    elif ch in ("'", '"'):
                        quote = ch
                    elif ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth -= 1
                        if depth == 0:
                            j += 1
                            break
                    j += 1
                i = j
                continue
            if j < n and info[j] in ("'", '"'):
                quote = info[j]
                j += 1
                escaped = False
                while j < n:
                    ch = info[j]
                    if escaped:
                        escaped = False
                    elif ch == "\\":
                        escaped = True
                    elif ch == quote:
                        j += 1
                        break
                    j += 1
                i = j
                continue
        out.append(info[i])
        i += 1
    return "".join(out)


def _clean_fence_info_string(info: str) -> str:
    """Extract canonical language token from a raw Markdown fence info string."""
    stripped = _strip_fence_attributes(info or "").strip()
    if not stripped:
        return ""
    for raw_tok in re.split(r"[\s,]+", stripped):
        lang = normalize_language_name(raw_tok)
        if lang:
            return lang
    return ""


def _iter_fenced_segments(text: str) -> List[Tuple[bool, List[str]]]:
    """Split Markdown lines into (is_fenced, lines) segments using a CommonMark fence state machine."""
    segments: List[Tuple[bool, List[str]]] = []
    buf: List[str] = []
    active_char = ""
    active_len = 0

    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not active_char:
            m = _FENCE_OPEN_RE.match(line)
            if m:
                marker = m.group(2)
                info = m.group(3)
                # CommonMark: backtick fence info string cannot contain backticks
                if not (marker[0] == "`" and "`" in info):
                    if buf:
                        segments.append((False, buf))
                        buf = []
                    active_char = marker[0]
                    active_len = len(marker)
                    buf = [line]
                    continue
            buf.append(line)
        else:
            buf.append(line)
            if re.match(rf"^[ \t]*{re.escape(active_char)}{{{active_len},}}[ \t]*$", line):
                segments.append((True, buf))
                buf = []
                active_char = ""
                active_len = 0

    if buf:
        segments.append((bool(active_char), buf))
    return segments


def clean_raw_markdown(text: str) -> str:
    """Preserve raw Markdown untouched except stripping framework props on opening fence lines."""
    if not text:
        return ""
    out_lines: List[str] = []
    for is_fenced, lines in _iter_fenced_segments(text):
        if is_fenced and lines:
            m = _FENCE_OPEN_RE.match(lines[0])
            if m:
                indent, marker, info = m.group(1), m.group(2), m.group(3)
                cleaned_info = _clean_fence_info_string(info)
                lines = [f"{indent}{marker}{cleaned_info}"] + lines[1:]
        out_lines.extend(lines)
    return "\n".join(out_lines).strip()


def _is_line_node(tag) -> bool:
    class_attr = tag.get("class") or []
    tokens = class_attr if isinstance(class_attr, list) else str(class_attr).split()
    for token in tokens:
        low = token.lower()
        if any(skip in low for skip in _LINE_IGNORE_HINTS):
            continue
        if low == "line" or any(hint in low for hint in _CODE_LINE_CLASS_HINTS):
            return True
    return False


def _is_code_noise_node(tag) -> bool:
    if tag.name in ("button",) or tag.get("role") == "button":
        return True
    cls = " ".join(tag.get("class") or []) if isinstance(tag.get("class"), list) else str(tag.get("class") or "")
    cls_low = cls.lower()
    if any(hint in cls_low for hint in _CODE_NOISE_HINTS):
        return True
    if tag.has_attr("data-line-number"):
        return True
    return False


def _pre_text(pre) -> str:
    """取 <pre> 的代码文本：剥离行号/按钮，还原 <br> 与行元素换行，保留原始缩进。"""
    pre_copy = BeautifulSoup(str(pre), "html.parser").find("pre") or pre

    for noise in list(pre_copy.find_all(True)):
        if getattr(noise, "attrs", None) is not None and _is_code_noise_node(noise):
            noise.decompose()

    for br in pre_copy.find_all("br"):
        br.replace_with("\n")

    line_nodes = [tag for tag in pre_copy.find_all(True) if _is_line_node(tag)]
    if line_nodes:
        # 取最内层行节点：避免外层容器（如 code-block-lines）把多行拼成单行
        selected = [
            node for node in line_nodes
            if not any(other is not node and node in other.parents for other in line_nodes)
        ]
        return "\n".join(
            node.get_text().replace("\xa0", " ").rstrip("\r\n") for node in selected
        )

    # 通用兜底：部分编辑器用 <div>/<p>/<li> 包裹每行但没有 line 类名
    block_children = [
        tag for tag in pre_copy.find_all(["div", "p", "li", "tr"])
        if not tag.find(["div", "p", "li", "tr"])
    ]
    if len(block_children) >= 2:
        for blk in block_children:
            txt = blk.get_text()
            if not txt.endswith("\n"):
                blk.append(NavigableString("\n"))

    return pre_copy.get_text().replace("\xa0", " ")


def _clean_code_text(code_text: str) -> str:
    lines = [line.rstrip() for line in code_text.splitlines()]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    # 某些高亮器会把首行再包一层同名行，去掉重复首行
    if len(lines) > 2:
        first = lines[0].strip().replace(" ", "")
        second = lines[1].strip().replace(" ", "")
        if first and first == second:
            lines = lines[1:]
    return "\n".join(lines)


def infer_code_language(code_text: str) -> str:
    """只在代码块没有 DOM 语言标注时做保守推断，宁可留空也不乱标。"""
    text = (code_text or "").lstrip()
    if not text:
        return ""
    if text[0] in "{[":
        try:
            json.loads(text)
            return "json"
        except Exception:
            pass

    lines = text.splitlines()
    first = lines[0].strip()
    if first.startswith(("curl ", "$ curl")):
        return "bash"
    if first.startswith(("#!/bin/", "$ ", "sudo ", "apt ", "npm ", "pnpm ",
                         "yarn ", "git ", "docker ", "pip ", "uv ", "cargo ",
                         "irm ", "mkdir ", "cd ")):
        return "bash"
    if re.match(r"^from\s+[\w.]+\s+import\s+", text) or re.match(r"^import\s+[\w.]+\s*$", first):
        return "python"
    if re.match(r"^(async\s+)?def\s+\w+\(", text) or re.match(r"^class\s+\w+\([^)]*\):", first):
        return "python"
    if re.search(r"^(?:pub\s+)?fn\s+\w+\s*\(", text, re.M) and (
        "let mut " in text or "use std::" in text or "#[derive(" in text or "println!(" in text
    ):
        return "rust"
    if re.match(r"^#include\s+[<\"].+[>\"]", first):
        if "std::" in text or "template<" in text or "namespace " in text:
            return "cpp"
        return "c"
    if re.match(r"^(?:int|void)\s+main\s*\(", first) and "printf(" in text:
        return "c"
    if "using System;" in text or (re.search(r"^\s*namespace\s+[\w.]+", text, re.M) and "public class " in text):
        return "csharp"
    if first.startswith(("package main", "func ")):
        return "go"
    if first.lower().startswith(("<!doctype html", "<html")):
        return "html"
    if re.match(r"^select\b", text, re.I) and re.search(r"\bfrom\b", text, re.I):
        return "sql"
    if re.match(r"^(?:interface|type)\s+\w+\s*[={<]", first) or re.search(r":\s*(?:string|number|boolean|Promise<)", text):
        return "typescript"
    if first.startswith(("const ", "let ", "var ", "function ", "export ")) or re.match(r"^import\s+.+\s+from\s+['\"]", first):
        return "javascript"
    if re.match(r"^(?:GET|POST|PUT|DELETE|PATCH|HEAD)\s+(?:https?://|/)", first):
        return "http"
    # 保守 YAML 判定：至少 3 行且包含典型缩进键值或列表项，排除 SSE / HTTP 段落
    if len(lines) >= 3 and not first.startswith(("event:", "data:", "HTTP/")):
        kv_lines = sum(1 for ln in lines[:12] if re.match(r"^[ \t]*(?:-\s+)?[A-Za-z_][\w.-]*:\s*(?:\S.*)?$", ln))
        indented = sum(1 for ln in lines[:12] if re.match(r"^[ ]{2,}(?:-\s+|\w)", ln))
        if kv_lines >= 3 and indented >= 1:
            return "yaml"
    return ""


def _fence_language(pre, code_text: str) -> str:
    candidates = [pre, pre.find("code")]
    p = pre.parent
    for _ in range(2):
        if p is None or p.name in ("body", "main", "article", "section", "[document]"):
            break
        candidates.append(p)
        p = p.parent

    for node in candidates:
        if node is None or getattr(node, "attrs", None) is None:
            continue
        for attr in ("data-jeik-lang", "data-language", "data-lang", "data-code-lang", "data-syntax"):
            val = node.get(attr)
            if val:
                lang = normalize_language_name(str(val))
                if lang:
                    return lang
        if node.name in ("pre", "code") and node.get("lang"):
            lang = normalize_language_name(str(node.get("lang")))
            if lang:
                return lang
        classes = node.get("class") or []
        for name in (classes if isinstance(classes, list) else str(classes).split()):
            if name.startswith("language-"):
                lang = normalize_language_name(name[len("language-"):])
                if lang:
                    return lang
            match = re.fullmatch(r"(?:lang|highlight|brush)-([\w#+.-]+)", name, re.I)
            if match:
                lang = normalize_language_name(match.group(1))
                if lang:
                    return lang
    return infer_code_language(code_text)


def _normalize_markdown_spacing(text: str) -> str:
    """只压缩围栏代码块**之外**的空格与空行，且保留列表行首缩进。"""
    chunks: List[str] = []
    for is_fenced, lines in _iter_fenced_segments(text):
        if is_fenced:
            chunks.append("\n".join(lines))
        else:
            norm_lines = []
            for ln in lines:
                m = re.match(r"^([ \t]*)(.*)$", ln)
                if m:
                    lead, rest = m.group(1), m.group(2)
                    rest = re.sub(r"[ \t]+", " ", rest).rstrip()
                    norm_lines.append(f"{lead}{rest}" if rest else "")
                else:
                    norm_lines.append("")
            chunk = "\n".join(norm_lines)
            chunk = re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", chunk)
            chunks.append(chunk)
    return "\n".join(chunks)


def _normalize_sample_code(code: str) -> str:
    """
    修正部分高亮器 innerText 的双换行：它们把每个行元素都当成块级节点，
    取文本后变成“每行后多一个空行”。仅当空行占比异常高时才压缩，
    避免误伤真正带空行的代码。
    """
    lines = code.split("\n")
    blanks = sum(1 for line in lines if not line.strip())
    if lines and blanks > len(lines) / 3:
        code = re.sub(r"\n{2,}", "\n", code)
    return code

_SKIP_LINK_RE = re.compile(
    r"^(?:skip\s+to\s+(?:main\s+)?content|跳转到主要内容|跳到主要内容|返回顶部|back\s+to\s+top)$",
    re.I,
)
_PURE_TOGGLE_SUMMARY_RE = re.compile(
    r"^(?:显示|隐藏|展开|收起|show|hide|expand|collapse)"
    r"(?:\s+(?:子属性|全部|更多|属性|child\s+attributes|properties|details|more))?$",
    re.I,
)
_UI_BUTTON_TEXT_RE = re.compile(
    r"^(?:copy|copied|failed|copy\s+markdown|open\s+markdown|复制|已复制|复制代码|复制页面|复制全文|复制本文|复制\s*markdown|复制\s*md\s*格式|esc|cancel|close|search|搜索|menu|菜单|show\s+more|view\s+more|展开|收起)$",
    re.I,
)
_UI_BUTTON_HINT_RE = re.compile(
    r"(?:copy|clipboard|close|search|menu|theme|toggle|share|edit|feedback|dismiss|cancel|page-actions)",
    re.I,
)
_LOADING_EXACT_TEXTS = frozenset({
    "Loading...", "Loading", "加载中...", "正在加载...", "No results",
})


def _attr_text(el: Tag) -> str:
    parts: List[str] = []
    for key in ("class", "id", "role", "aria-label", "title", "data-slot", "data-layout-item"):
        val = el.get(key)
        if isinstance(val, list):
            parts.extend(str(v) for v in val)
        elif val:
            parts.append(str(val))
    return " ".join(parts)


def _clean_text_len(el: Tag) -> int:
    clone = BeautifulSoup(str(el), "html.parser")
    for chrome in clone.find_all(["nav", "aside", "footer", "header"]):
        chrome.decompose()
    for chrome in clone.find_all(attrs={"role": re.compile(r"^(?:navigation|complementary|banner|contentinfo|dialog|search)$", re.I)}):
        chrome.decompose()
    return len(re.sub(r"\s+", " ", clone.get_text()).strip())


def _pick_main_container(soup: BeautifulSoup) -> Tag:
    """Select the cleanest main content root (<article> preferred over <main> when substantial)."""
    def visible_candidates(selector_names: Tuple[str, ...], role_name: str) -> List[Tag]:
        found: List[Tag] = []
        for el in soup.find_all(True):
            if getattr(el, "attrs", None) is None:
                continue
            if el.name not in selector_names and str(el.get("role") or "").lower() != role_name:
                continue
            if el.has_attr("hidden") or el.has_attr("inert"):
                continue
            style = str(el.get("style") or "").lower().replace(" ", "")
            if "display:none" in style or "visibility:hidden" in style:
                continue
            found.append(el)
        return found

    articles = visible_candidates(("article",), "article")
    mains = visible_candidates(("main",), "main")

    best_article = max(articles, key=_clean_text_len) if articles else None
    best_main = max(mains, key=_clean_text_len) if mains else None

    if best_article is not None:
        art_len = _clean_text_len(best_article)
        main_len = _clean_text_len(best_main) if best_main is not None else 0
        if best_main is None or art_len >= max(200, int(0.35 * main_len)):
            return best_article
    if best_main is not None and _clean_text_len(best_main) >= 50:
        return best_main
    return soup


def _strip_ui_and_hidden_noise(root: Tag, only_main_content: bool = True) -> None:
    """Remove scripts, hidden/ARIA-hidden UI chrome, dialogs, action buttons, and loading skeletons."""
    for tag in root(["script", "style", "head", "noscript", "svg", "iframe"]):
        tag.decompose()

    if only_main_content:
        for tag in list(root(["footer", "nav", "aside"])):
            tag.decompose()
        for header in list(root.find_all("header")):
            if getattr(header, "attrs", None) is None:
                continue
            # Keep <header> only when it acts purely as an article title wrapper without nav/links
            if header.find("nav") or len(header.find_all("a")) >= 3 or not header.find(["h1", "h2"]):
                header.decompose()
        for el in list(root.find_all(True)):
            if getattr(el, "attrs", None) is None:
                continue
            role = str(el.get("role") or "").lower()
            if role in ("navigation", "complementary", "banner", "contentinfo", "search", "dialog", "alertdialog"):
                el.decompose()
                continue
            attrs_low = _attr_text(el).lower()
            if any(k in attrs_low for k in (
                "table-of-contents", "table_of_contents", "breadcrumb",
                "pagination-nav", "docs-pagination", "toc-content",
            )) or el.get("id") in ("table-of-contents", "table-of-contents-layout"):
                if not el.find(["pre", "table"]):
                    el.decompose()
                    continue
        for a in list(root.find_all("a")):
            if getattr(a, "attrs", None) is None:
                continue
            href = (a.get("href") or "").strip()
            txt = re.sub(r"\s+", " ", a.get_text()).strip()
            if href.startswith("#") and _SKIP_LINK_RE.match(txt):
                a.decompose()

    # Remove modals/search dialogs regardless of only_main_content
    for el in list(root.find_all(True)):
        if getattr(el, "attrs", None) is None:
            continue
        if el.name == "dialog" or str(el.get("role") or "").lower() in ("dialog", "alertdialog", "search") or str(el.get("aria-modal") or "").lower() == "true":
            el.decompose()

    # Remove ARIA-hidden, screen-reader-only, hidden/inert UI nodes, and loading placeholders (skip <pre>)
    for el in list(root.find_all(True)):
        if getattr(el, "attrs", None) is None or el.parent is None:
            continue
        if el.name == "pre" or el.find_parent("pre") is not None:
            continue

        cls_list = el.attrs.get("class", [])
        cls_name = " ".join(cls_list) if isinstance(cls_list, list) else str(cls_list or "")
        cls_low = cls_name.lower()
        data_slot = str(el.get("data-slot") or "").lower()

        if "jeik-tab-panel" not in cls_low:
            if el.has_attr("hidden") or el.has_attr("inert"):
                el.decompose()
                continue
            style = str(el.get("style") or "").lower().replace(" ", "")
            if "display:none" in style or "visibility:hidden" in style:
                el.decompose()
                continue

        if "sr-only" in cls_low or "visually-hidden" in cls_low or data_slot == "sr-only":
            el.decompose()
            continue

        if str(el.get("aria-hidden") or "").lower() == "true":
            if not el.find(["pre", "table", "h1", "h2", "h3", "h4", "h5", "h6"]):
                el.decompose()
                continue

        if any(k in cls_low for k in ("loadingring", "loadingspinner", "skeleton-wrapper", "loading-skeleton", "placeholder-glow")):
            if not el.find(["p", "pre", "code", "table", "h1", "h2", "h3", "h4", "h5", "h6"]):
                el.decompose()
                continue

        txt = el.get_text().strip()
        if txt in _LOADING_EXACT_TEXTS and not el.find(["p", "pre", "code", "table", "h1", "h2", "h3", "h4", "h5", "h6"]):
            el.decompose()
            continue

    # Clean UI action buttons and pure toggle <summary> labels (skip <pre>)
    for btn in list(root.find_all(True)):
        if getattr(btn, "attrs", None) is None or btn.parent is None:
            continue
        if btn.name != "button" and str(btn.get("role") or "").lower() != "button":
            continue
        if btn.find_parent("pre") is not None:
            continue

        txt = re.sub(r"\s+", " ", btn.get_text()).strip()
        hint = _attr_text(btn)
        if btn.find_parent(["h1", "h2", "h3", "h4", "h5", "h6"]):
            if not txt or txt == "#" or _UI_BUTTON_TEXT_RE.match(txt) or _UI_BUTTON_HINT_RE.search(hint):
                btn.decompose()
            else:
                btn.unwrap()
            continue
        if btn.find_parent("summary"):
            if not txt or _UI_BUTTON_TEXT_RE.match(txt) or _UI_BUTTON_HINT_RE.search(hint):
                btn.decompose()
            else:
                btn.unwrap()
            continue
        if btn.find(["h1", "h2", "h3", "h4", "h5", "h6", "table", "pre"]):
            continue
        if (
            _UI_BUTTON_TEXT_RE.match(txt)
            or _UI_BUTTON_HINT_RE.search(hint)
            or btn.has_attr("data-code")
            or btn.has_attr("data-clipboard-text")
            or (not btn.find("a") and len(txt) <= 32)
        ):
            btn.decompose()

    for summary in list(root.find_all("summary")):
        if getattr(summary, "attrs", None) is None or summary.parent is None:
            continue
        if summary.find("code"):
            continue
        stxt = re.sub(r"\s+", " ", summary.get_text()).strip()
        if _PURE_TOGGLE_SUMMARY_RE.match(stxt):
            summary.decompose()


def _inject_semantic_whitespace(root: Tag) -> None:
    """Insert single spaces between adjacent inline elements and newlines around blocks."""
    for el in list(root.find_all(True)):
        if getattr(el, "attrs", None) is None or el.parent is None:
            continue
        if el.name in ("pre", "jeik-pre"):
            continue
        cls = " ".join(el.get("class") or []) if isinstance(el.get("class"), list) else str(el.get("class") or "")
        if "jeik-schema-item" in cls:
            continue

        if el.name in _INLINE_TAGS:
            el_txt = el.get_text()
            if not el_txt:
                continue
            nxt = el.next_sibling
            if isinstance(nxt, Tag):
                nxt_txt = nxt.get_text()
                if (
                    nxt_txt
                    and not el_txt[-1].isspace()
                    and el_txt[-1] not in _NO_SPACE_AFTER_CHARS
                    and not nxt_txt[0].isspace()
                    and nxt_txt[0] not in _NO_SPACE_BEFORE_CHARS
                ):
                    el.insert_after(NavigableString(" "))
            elif isinstance(nxt, NavigableString):
                s = str(nxt)
                if (
                    s
                    and not el_txt[-1].isspace()
                    and el_txt[-1] not in _NO_SPACE_AFTER_CHARS
                    and not s[0].isspace()
                    and s[0] not in _NO_SPACE_BEFORE_CHARS
                ):
                    el.insert_after(NavigableString(" "))

            prv = el.previous_sibling
            if isinstance(prv, NavigableString):
                s = str(prv)
                if (
                    s
                    and not s[-1].isspace()
                    and s[-1] not in _NO_SPACE_AFTER_CHARS
                    and not el_txt[0].isspace()
                    and el_txt[0] not in _NO_SPACE_BEFORE_CHARS
                ):
                    el.insert_before(NavigableString(" "))

        elif el.name in _BLOCK_DISPLAY_TAGS:
            nxt = el.next_sibling
            if isinstance(nxt, Tag) or (isinstance(nxt, NavigableString) and str(nxt) and not str(nxt).startswith("\n")):
                el.insert_after(NavigableString("\n"))
            prv = el.previous_sibling
            if isinstance(prv, NavigableString) and str(prv) and not str(prv).endswith("\n"):
                el.insert_before(NavigableString("\n"))


def _render_schema_trees(work_soup: BeautifulSoup) -> None:
    """Render nested OpenAPI/Swagger schema items bottom-up so nested fields are never lost."""
    def is_schema_item(tag: Tag) -> bool:
        cls = tag.get("class") or []
        cls_str = " ".join(cls) if isinstance(cls, list) else str(cls)
        return "openapi-schema__list-item" in cls_str or "schema-property" in cls_str

    items = sorted(
        [el for el in work_soup.find_all(is_schema_item)],
        key=lambda el: len(list(el.parents)),
        reverse=True,
    )
    for item in items:
        if item.parent is None:
            continue
        in_child = lambda node: node.find_parent(class_="jeik-schema-item") is not None

        prop_el = next((e for e in item.find_all(class_=lambda c: c and "openapi-schema__property" in str(c)) if not in_child(e)), None)
        type_el = next((e for e in item.find_all(class_=lambda c: c and "openapi-schema__name" in str(c)) if not in_child(e)), None)
        req_els = [e for e in item.find_all(class_=lambda c: c and any(k in str(c).lower() for k in ("required", "nullable"))) if not in_child(e)]
        child_blocks = [c for c in item.find_all(class_="jeik-schema-item") if c.find_parent(class_="jeik-schema-item") is None]

        prop = prop_el.get_text().strip() if prop_el else ""
        type_name = type_el.get_text().strip() if type_el else ""
        badges = [r.get_text().strip() for r in req_els if r.get_text().strip()]

        if not prop and not type_name:
            continue

        header_parts = [f"- `{prop}`" if prop else "-"]
        if type_name:
            header_parts.append(f"*({type_name})*")
        for b in badges:
            header_parts.append(f"`[{b}]`")
        lines = [" ".join(header_parts)]

        # Capture direct descriptions without absorbing nested child schema blocks
        for p in item.find_all("p"):
            if in_child(p):
                continue
            p_txt = re.sub(r"\s+", " ", p.get_text()).strip()
            if p_txt:
                lines.append(f"  - {p_txt}")

        for cb in child_blocks:
            for cln in cb.get_text().splitlines():
                if cln.strip():
                    lines.append(f"  {cln}")

        holder = work_soup.new_tag("div", attrs={"class": "jeik-schema-item"})
        holder.string = "\n".join(lines)
        item.replace_with(holder)

    for holder in list(work_soup.find_all(class_="jeik-schema-item")):
        if holder.parent is not None:
            holder.replace_with(work_soup.new_string(f"\n\n{holder.get_text()}\n\n"))

    # 格式化嵌套折叠参数项 (如火山引擎 Ark 等细节结构)
    for collapse in sorted(
        work_soup.find_all(class_=lambda c: c and "doc-collapse" in str(c)),
        key=lambda el: len(list(el.parents)),
        reverse=True,
    ):
        summary = collapse.find("summary")
        if summary:
            _inject_semantic_whitespace(summary)
            stxt = re.sub(r"\s+", " ", summary.get_text()).strip()
            if stxt:
                summary.replace_with(work_soup.new_string(f"\n\n- **{stxt}**\n\n"))
            else:
                summary.decompose()


class ContentTransformer:
    """
    负责将浏览器渲染后的 HTML 按需拆解转换为多样化目标格式：
    - Markdown (高保真代码框还原、表格对齐、层级标题)
    - Clean HTML (仅清洗掉不可见脚本与广告)
    - Raw HTML (原始 DOM 镜像)
    - Text (人类可读纯文本)
    - Links (提取所有超链接结构列表)
    - Metadata (抽取标题、关键词、描述)
    """

    @staticmethod
    def extract_metadata(soup: BeautifulSoup) -> Dict[str, Any]:
        meta = {}
        title = soup.find("title")
        meta["title"] = title.get_text().strip() if title else ""
        
        desc = soup.find("meta", attrs={"name": re.compile(r"description", re.I)}) or \
               soup.find("meta", attrs={"property": re.compile(r"og:description", re.I)})
        meta["description"] = desc.get("content", "").strip() if desc else ""

        kw = soup.find("meta", attrs={"name": re.compile(r"keywords", re.I)})
        meta["keywords"] = kw.get("content", "").strip() if kw else ""
        return meta

    @staticmethod
    def extract_links(soup: BeautifulSoup, base_url: Optional[str] = None) -> List[Dict[str, str]]:
        links = []
        for a in soup.find_all("a"):
            href = a.get("href", "").strip()
            text = a.get_text().strip()
            if href:
                full_href = urljoin(base_url, href) if base_url else href
                links.append({"text": text, "href": full_href})
        return links

    @classmethod
    def extract_sidebar_navigation(cls, soup: BeautifulSoup, base_url: Optional[str] = None) -> str:
        """
        高保真提取文档系统（Docusaurus, Mintlify, VitePress, DingTalk, Nextra 等）的侧边栏菜单与超链接：
        - 识别目录分组与接口列表；
        - 将相对路径解析为完整的绝对 HTTP/HTTPS URL；
        - 标准化 HTTP Method 标记 (POST / GET / PUT / DELETE)；
        - 挂载为清晰严谨的 Markdown 目录导航。
        """
        # 兼容自愈：优先定位显式侧边栏容器；只有传入的就是侧边栏片段本身时才回退到 soup
        aside = soup.find("aside") or soup.find(class_=lambda c: c and any(k in str(c).lower() for k in ["sidebar", "doc-sidebar", "menu__list", "docs-nav", "treemenu", "layout-sider"]))
        if not aside and not soup.find(["html", "body", "main"]):
            if len(soup.find_all("a")) >= 2:
                aside = soup
        if not aside:
            return ""

        all_links = aside.find_all("a")
        if len(all_links) < 2:
            return ""

        grouped_sections = []
        seen_hrefs = set()

        # 1. 优先尝试适配 Docusaurus 风格的分类 (theme-doc-sidebar-item-category)
        docusaurus_cats = aside.find_all(class_=lambda c: c and "theme-doc-sidebar-item-category" in str(c))
        for cat in docusaurus_cats:
            title_el = cat.find(class_=lambda c: c and any(k in str(c) for k in ["menu__list-item-collapsible", "menu__link--sublist", "category"]))
            if not title_el:
                title_el = cat.find(["a", "span", "div", "button"])
            cat_title = title_el.get_text().strip() if title_el else ""
            if not cat_title or len(cat_title) > 30 or any(bad in cat_title for bad in ["⌘K", "Ctrl", "搜索"]):
                continue

            cat_links = []
            for a in cat.find_all("a"):
                href = a.get("href", "").strip()
                if not href or href.startswith("javascript:"):
                    continue
                full_href = urljoin(base_url, href) if base_url else href
                if full_href in seen_hrefs:
                    continue
                seen_hrefs.add(full_href)
                txt = a.get_text().strip()
                txt = re.sub(r'^(POST|GET|PUT|DELETE|PATCH)([A-Za-z\u4e00-\u9fa5])', r'\1 \2', txt)
                cat_links.append((txt, full_href))
            if cat_links:
                grouped_sections.append((cat_title, cat_links))

        # 2. 如果未命中 Docusaurus 风格，尝试通用按钮/标题分组 (如 MiMo, Mintlify)
        if not grouped_sections:
            category_btns = aside.find_all(lambda el: el.name in ["button", "h3", "h4", "h5", "div"] and 0 < len(el.get_text().strip()) <= 20 and not el.find("a"))
            valid_categories = []
            for btn in category_btns:
                btn_txt = btn.get_text().strip()
                if (
                    btn_txt in ["Ctrl", "⌘K", "⌘", "Ctrl+K", "搜索文档", "搜索", "Search", ""]
                    or _UI_BUTTON_TEXT_RE.match(btn_txt)
                    or _UI_BUTTON_HINT_RE.search(_attr_text(btn))
                    or str(btn.get("aria-hidden") or "").lower() == "true"
                ):
                    continue
                p = btn.parent
                while p and p != aside and len(p.find_all("a")) == 0:
                    p = p.parent
                if p and len(p.find_all("a")) > 0:
                    valid_categories.append((btn_txt, p))

            if valid_categories:
                for cat_title, container in valid_categories:
                    cat_links = []
                    for a in container.find_all("a"):
                        href = a.get("href", "").strip()
                        if not href or href.startswith("javascript:"):
                            continue
                        full_href = urljoin(base_url, href) if base_url else href
                        if full_href in seen_hrefs:
                            continue
                        seen_hrefs.add(full_href)
                        txt = a.get_text().strip()
                        txt = re.sub(r'^(POST|GET|PUT|DELETE|PATCH)([A-Za-z\u4e00-\u9fa5])', r'\1 \2', txt)
                        cat_links.append((txt, full_href))
                    if cat_links:
                        grouped_sections.append((cat_title, cat_links))

        # 3. 收集未分组的剩余链接
        remaining_links = []
        for a in all_links:
            href = a.get("href", "").strip()
            if not href or href.startswith("javascript:"):
                continue
            full_href = urljoin(base_url, href) if base_url else href
            if full_href not in seen_hrefs:
                seen_hrefs.add(full_href)
                txt = a.get_text().strip()
                txt = re.sub(r'^(POST|GET|PUT|DELETE|PATCH)([A-Za-z\u4e00-\u9fa5])', r'\1 \2', txt)
                remaining_links.append((txt, full_href))

        if not grouped_sections and not remaining_links:
            return ""

        md_lines = ["\n\n---\n\n## 📚 关联文档与目录导航 (Sidebar Links)\n"]
        if remaining_links and grouped_sections:
            md_lines.append("\n### 核心接口\n")
            for txt, href in remaining_links:
                md_lines.append(f"- [{txt}]({href})")
        elif remaining_links:
            for txt, href in remaining_links:
                md_lines.append(f"- [{txt}]({href})")

        for cat_title, cat_links in grouped_sections:
            md_lines.append(f"\n### {cat_title}\n")
            for txt, href in cat_links:
                md_lines.append(f"- [{txt}]({href})")

        return "\n".join(md_lines)

    @staticmethod
    def extract_download_links(downloads_data: Optional[List[Dict[str, str]]]) -> str:
        """把浏览器端探测到的下载入口渲染为 Markdown 附录章节。"""
        if not downloads_data:
            return ""
        groups: Dict[str, List[Tuple[str, str]]] = {}
        seen_urls = set()
        for item in downloads_data:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "").strip()
            if not url.startswith(("http://", "https://")) or url in seen_urls:
                continue
            seen_urls.add(url)
            label = re.sub(r"\s+", " ", str(item.get("label") or "Download")).strip() or "Download"
            label = label.replace("[", "(").replace("]", ")")
            group = re.sub(r"\s+", " ", str(item.get("group") or "")).strip()
            groups.setdefault(group, []).append((label, url))
        if not groups:
            return ""
        lines = ["\n\n---\n\n## ⬇️ 下载链接 (Download Links)\n"]
        for group, entries in groups.items():
            if group:
                lines.append(f"\n### {group}\n")
            else:
                lines.append("\n")
            for label, url in entries:
                lines.append(f"- [{label}]({url})")
        return "\n".join(lines)

    @classmethod
    def extract_in_page_toc(cls, soup: BeautifulSoup) -> str:
        """从文档主体的 H2/H3 标题自动构建本页大纲目录 (In-Page Table of Contents)"""
        headings = soup.find_all(["h2", "h3"])
        valid_h = []
        for h in headings:
            t = h.get_text().strip()
            if not t or any(k in t.lower() for k in ["目录", "contents", "导航", "附录", "代码示例", "相关链接"]):
                continue
            valid_h.append((h.name, t))

        if len(valid_h) < 2:
            return ""

        lines = ["\n\n## 📑 本页大纲目录 (Table of Contents)\n"]
        for tag_name, t in valid_h:
            indent = "  " if tag_name == "h3" else ""
            lines.append(f"{indent}- {t}")
        return "\n".join(lines)

    @classmethod
    def extract_pagination(cls, soup: BeautifulSoup, base_url: Optional[str] = None) -> str:
        """提取底部分页 (Previous / Next) 导航"""
        nav = soup.find(class_=lambda c: c and any(k in str(c) for k in ["pagination-nav", "docs-pagination"]))
        if not nav:
            nav = soup.find("nav", attrs={"aria-label": re.compile(r"pagination|pages", re.I)})
        if not nav:
            return ""

        prev_a = nav.find(class_=lambda c: c and "prev" in str(c))
        next_a = nav.find(class_=lambda c: c and "next" in str(c))

        parts = []
        if prev_a and prev_a.get("href"):
            txt = prev_a.get_text().replace("Previous", "").replace("上一页", "").strip() or "Previous"
            href = urljoin(base_url, prev_a["href"]) if base_url else prev_a["href"]
            parts.append(f"**Previous:** [{txt}]({href})")

        if next_a and next_a.get("href"):
            txt = next_a.get_text().replace("Next", "").replace("下一页", "").strip() or "Next"
            href = urljoin(base_url, next_a["href"]) if base_url else next_a["href"]
            parts.append(f"**Next:** [{txt}]({href})")

        if parts:
            return "\n\n---\n\n" + " | ".join(parts) + "\n"
        return ""

    @classmethod
    def extract_header_navigation(
        cls,
        soup: BeautifulSoup,
        base_url: Optional[str] = None,
        header_links: Optional[List[Dict[str, str]]] = None
    ) -> str:
        """提取顶栏菜单与全局导航 (Header Navigation)"""
        links_to_use = []
        seen = set()
        if header_links:
            for it in header_links:
                t = it.get("text", "").strip()
                h = it.get("href", "").strip()
                if t and h and h != "#" and not h.startswith("javascript:"):
                    full_h = urljoin(base_url, h) if base_url else h
                    if full_h not in seen:
                        seen.add(full_h)
                        links_to_use.append((t, full_h))
        else:
            header_el = soup.find(["header", "nav"]) or soup.find(class_=lambda c: c and "navbar" in str(c).lower())
            if header_el:
                for a in header_el.find_all("a"):
                    t = a.get_text().strip()
                    h = a.get("href", "").strip()
                    if t and h and h != "#" and not h.startswith("javascript:"):
                        full_h = urljoin(base_url, h) if base_url else h
                        if full_h not in seen:
                            seen.add(full_h)
                            links_to_use.append((t, full_h))

        if not links_to_use:
            return ""

        md_lines = ["\n\n---\n\n## 🌐 顶栏与全局导航 (Header Navigation)\n"]
        for t, h in links_to_use:
            md_lines.append(f"- [{t}]({h})")
        return "\n".join(md_lines)

    @classmethod
    def extract_contacts_and_footer(
        cls,
        soup: BeautifulSoup,
        base_url: Optional[str] = None,
        contacts_data: Optional[List[Dict[str, str]]] = None,
        footer_text: Optional[str] = None
    ) -> str:
        """高保真提取联系方式、商务/技术支持、社区渠道 (Discord/GitHub/Twitter/微信) 与版权声明"""
        contacts_list = []
        seen = set()
        if contacts_data:
            for it in contacts_data:
                t = it.get("text", "").strip()
                h = it.get("href", "").strip()
                if h and h != "#" and not h.startswith("javascript:"):
                    full_h = urljoin(base_url, h) if base_url else h
                    if full_h not in seen:
                        seen.add(full_h)
                        contacts_list.append((t or full_h, full_h))
        else:
            contact_re = re.compile(r"联系|contact|support|email|mail|discord|github|twitter|wechat|微信|telegram|反馈", re.I)
            for a in soup.find_all("a"):
                t = a.get_text().strip()
                h = a.get("href", "").strip()
                if not h or h == "#" or h.startswith("javascript:"):
                    continue
                lower_h = h.lower()
                if contact_re.search(t) or lower_h.startswith("mailto:") or any(k in lower_h for k in ["contact", "discord.gg", "twitter.com", "github.com"]):
                    full_h = urljoin(base_url, h) if base_url else h
                    if full_h not in seen:
                        seen.add(full_h)
                        label = t or (full_h[7:] if lower_h.startswith("mailto:") else full_h)
                        contacts_list.append((label, full_h))

        if not contacts_list and not (footer_text and footer_text.strip()):
            return ""

        md_lines = ["\n\n---\n\n## 📞 联系方式与社区支持 (Contact & Community)\n"]
        for t, h in contacts_list:
            lower_h = h.lower()
            if lower_h.startswith("mailto:"):
                email_addr = h[7:]
                md_lines.append(f"- **官方/技术支持邮箱:** [{email_addr}]({h})")
            elif "discord.gg" in lower_h:
                md_lines.append(f"- **Discord 开发者社区:** [{t or 'Join Discord'}]({h})")
            elif "github.com" in lower_h:
                md_lines.append(f"- **GitHub 官方仓库:** [{t or 'GitHub Repo'}]({h})")
            elif "twitter.com" in lower_h or "x.com" in lower_h:
                md_lines.append(f"- **Twitter / X 官方动态:** [{t or 'Follow Twitter'}]({h})")
            elif "contact" in lower_h or "联系" in t:
                md_lines.append(f"- **商务与技术支持:** [{t or '联系我们'}]({h})")
            else:
                md_lines.append(f"- [{t}]({h})")

        if footer_text and footer_text.strip():
            for line in footer_text.splitlines():
                line_str = line.strip()
                if any(k in line_str.lower() for k in ["copyright", "wechat", "微信", "icp", "公网安备", "all rights reserved"]):
                    md_lines.append(f"- {line_str}")

        return "\n".join(md_lines)

    @classmethod
    def transform(
        cls,
        raw_html: str,
        formats: List[OutputFormat],
        only_main_content: bool = True,
        drawers_text: Optional[str] = None,
        base_url: Optional[str] = None,
        include_sidebar: bool = True,
        sidebar_html: Optional[str] = None,
        code_samples: Optional[List[Dict[str, str]]] = None,
        pagination_html: Optional[str] = None,
        scenarios: Optional[List[Dict[str, str]]] = None,
        contacts_data: Optional[List[Dict[str, str]]] = None,
        footer_text: Optional[str] = None,
        header_links: Optional[List[Dict[str, str]]] = None,
        downloads_data: Optional[List[Dict[str, str]]] = None
    ) -> Dict[str, Any]:
        result = {}

        if OutputFormat.RAW_HTML in formats:
            result["rawHtml"] = raw_html

        soup = BeautifulSoup(raw_html, "html.parser")
        meta = cls.extract_metadata(soup)
        result["metadata"] = meta

        if OutputFormat.LINKS in formats:
            result["links"] = cls.extract_links(soup, base_url=base_url)

        # 在裁剪主体容器前，从完整文档中提取导航、分页、顶栏与联系方式元数据
        sidebar_md = ""
        if include_sidebar:
            if sidebar_html:
                sb_soup = BeautifulSoup(sidebar_html, "html.parser")
                sidebar_md = cls.extract_sidebar_navigation(sb_soup, base_url=base_url)
            else:
                sidebar_md = cls.extract_sidebar_navigation(soup, base_url=base_url)

        if pagination_html:
            p_soup = BeautifulSoup(pagination_html, "html.parser")
            pagination_md = cls.extract_pagination(p_soup, base_url=base_url)
        else:
            pagination_md = cls.extract_pagination(soup, base_url=base_url)

        header_md = cls.extract_header_navigation(soup, base_url=base_url, header_links=header_links)
        contacts_md = cls.extract_contacts_and_footer(
            soup, base_url=base_url, contacts_data=contacts_data, footer_text=footer_text
        )

        # 裁剪主体容器并清洗 UI 控件/隐藏弹窗/骨架屏噪音
        if only_main_content:
            main_node = _pick_main_container(soup)
            work_root = BeautifulSoup(str(main_node), "html.parser")
        else:
            work_root = soup

        _strip_ui_and_hidden_noise(work_root, only_main_content=only_main_content)

        # 真实代码编辑器精准识别 (Monaco Editor / CodeMirror / Ace)
        def is_real_code_editor(tag):
            if not tag or not tag.has_attr("class"):
                return False
            classes = tag.get("class", [])
            classes_list = classes if isinstance(classes, list) else str(classes).split()
            for c in classes_list:
                c_low = c.lower()
                if c_low in ["monaco-editor", "codemirror", "ace_editor"] or "monaco-editor" in c_low:
                    return True
            return False

        for monaco in work_root.find_all(is_real_code_editor):
            lines = []
            for line in monaco.find_all(class_=lambda c: c and "view-line" in str(c)):
                line_str = line.get_text().replace("\xa0", " ").rstrip("\r\n")
                if line_str and line_str not in lines:
                    lines.append(line_str)
            if lines:
                code_text = "\n".join(lines)
                pre = work_root.new_tag("pre")
                code = work_root.new_tag("code")
                code.string = code_text
                pre.append(code)
                monaco.replace_with(pre)
                continue

            raw_code = monaco.get_text().replace("\xa0", " ").strip()
            if raw_code and len(raw_code) > 10:
                pre = work_root.new_tag("pre")
                code = work_root.new_tag("code")
                code.string = raw_code
                pre.append(code)
                monaco.replace_with(pre)

        if OutputFormat.HTML in formats:
            result["html"] = str(work_root)

        if OutputFormat.TEXT in formats:
            result["text"] = re.sub(r"\s+", " ", work_root.get_text()).strip()

        if OutputFormat.MARKDOWN in formats:
            work_soup = BeautifulSoup(str(work_root), "html.parser")

            # 1. 先抽取并保护代码块（以占位符隔离，避免后续间距/Schema 处理误伤代码缩进）
            pre_placeholders: Dict[str, str] = {}
            for idx, pre in enumerate(list(work_soup.find_all("pre"))):
                if pre.parent is None:
                    continue
                code_text = _clean_code_text(_pre_text(pre))
                if not code_text:
                    pre.decompose()
                    continue
                fence = _fence_language(pre, code_text)
                token = f"__JEIK_PRE_BLOCK_{idx}__"
                pre_placeholders[token] = f"```{fence}\n{code_text}\n```"
                pre.replace_with(work_soup.new_string(f"\n\n{token}\n\n"))

            # 2. 自底向上渲染嵌套 OpenAPI / Swagger / 折叠参数树
            _render_schema_trees(work_soup)

            # 3. 注入通用内联/块级间距，消除相邻标签文本粘连
            _inject_semantic_whitespace(work_soup)

            # 提取本页大纲目录 (Table of Contents)
            in_page_toc = cls.extract_in_page_toc(work_soup)

            # 4. 标题转换与本页大纲目录自动挂载
            for i in range(6, 0, -1):
                for h in list(work_soup.find_all(f"h{i}")):
                    if h.parent is None:
                        continue
                    h_text = re.sub(r"\s+", " ", h.get_text()).strip()
                    if h_text:
                        if i == 1 and in_page_toc:
                            h.replace_with(f"\n\n# {h_text}\n\n{in_page_toc}\n\n")
                            in_page_toc = ""
                        else:
                            h.replace_with(f"\n\n{'#' * i} {h_text}\n\n")
                    else:
                        h.decompose()

            # 5. 表格
            for table in list(work_soup.find_all("table")):
                if table.parent is None:
                    continue
                rows = []
                for tr in table.find_all("tr"):
                    cells = [re.sub(r"\s+", " ", c.get_text()).strip() for c in tr.find_all(["th", "td"])]
                    if cells:
                        rows.append("| " + " | ".join(cells) + " |")
                if rows:
                    col_count = len(rows[0].split("|")) - 2
                    sep = "| " + " | ".join(["---"] * col_count) + " |"
                    table_md = "\n\n" + rows[0] + "\n" + sep + "\n" + "\n".join(rows[1:]) + "\n\n"
                    table.replace_with(table_md)

            # 6. 链接与列表（列表按由深到浅转换，保留嵌套结构）
            for a in list(work_soup.find_all("a")):
                if a.parent is None:
                    continue
                href = a.get("href", "").strip()
                text = re.sub(r"\s+", " ", a.get_text()).strip()
                if href and text:
                    full_href = urljoin(base_url, href) if base_url else href
                    a.replace_with(f"[{text}]({full_href})")

            for li in sorted(
                work_soup.find_all("li"),
                key=lambda el: len(list(el.parents)),
                reverse=True,
            ):
                if li.parent is None:
                    continue
                raw_li = li.get_text().strip()
                if not raw_li:
                    continue
                li_lines = [ln.rstrip() for ln in raw_li.splitlines() if ln.strip()]
                if not li_lines:
                    continue
                # 首行作为当前列表项，其余非代码块子行适当缩进
                formatted = [f"- {li_lines[0]}"]
                for sub_ln in li_lines[1:]:
                    if sub_ln.startswith("__JEIK_PRE_BLOCK_"):
                        formatted.append(f"\n{sub_ln}\n")
                    elif sub_ln.startswith("- "):
                        formatted.append(f"  {sub_ln}")
                    else:
                        formatted.append(f"  {sub_ln}")
                li.replace_with("\n" + "\n".join(formatted) + "\n")

            raw_text = work_soup.get_text()
            for token, fenced in pre_placeholders.items():
                raw_text = raw_text.replace(token, fenced)

            md_text = _normalize_markdown_spacing(raw_text)
            # 清除可能残留的孤立 Loading 占位符
            md_text = re.sub(r"(?:^|\n)[ \t]*(?:Loading\.\.\.|加载中\.\.\.)[ \t]*(?=\n|$)", "", md_text, flags=re.I)

            # 场景与用例代码示例挂载 (兼容旧调用传参)
            if scenarios:
                sc_lines = ["\n\n---\n\n## 💻 场景与代码示例 (Code Samples & Scenarios)\n"]
                for sc in scenarios:
                    name = sc.get("scenario", "").strip()
                    req = _normalize_sample_code(sc.get("requestCode", "").strip())
                    res = _normalize_sample_code(sc.get("responseJson", "").strip())
                    sc_lines.append(f"\n### 场景：{name}\n")
                    if req:
                        fence = infer_code_language(req)
                        sc_lines.append(f"\n#### 请求示例 (Request)\n\n```{fence}\n{req}\n```\n")
                    if res:
                        sc_lines.append(f"\n#### 响应示例 (Response)\n\n```json\n{res}\n```\n")
                md_text += "\n".join(sc_lines)
            if code_samples:
                code_lines = ["\n\n---\n\n## 💻 代码示例与多语言 SDK (Code Samples)\n"]
                for s in code_samples:
                    lang = s.get("language", "cURL").strip()
                    code = _normalize_sample_code(s.get("code", "").strip())
                    fence = normalize_language_name(lang) or lang.lower()
                    code_lines.append(f"\n### {lang}\n\n```{fence}\n{code}\n```\n")
                md_text += "\n".join(code_lines)

            # 浏览器端探测到的下载按钮/菜单直链
            downloads_md = cls.extract_download_links(downloads_data)
            if downloads_md:
                md_text += downloads_md

            # 底部分页导航挂载
            if pagination_md:
                md_text += f"\n\n{pagination_md}"

            # 顶栏菜单与全局导航挂载
            if header_md:
                md_text += f"\n\n{header_md}"

            # 如果提取到了抽屉/弹窗中的详细规则与细则，高保真挂载在附录章节中
            if drawers_text and drawers_text.strip():
                clean_drawers = re.sub(r"[ \t]+", " ", drawers_text.strip())
                clean_drawers = re.sub(r"\n\s*\n\s*\n+", "\n\n", clean_drawers)
                md_text += f"\n\n---\n\n## 📋 附录：详细活动规则与细则（弹窗/抽屉完整提取）\n\n{clean_drawers}"

            # 挂载文档目录与接口超链接导航
            if sidebar_md:
                md_text += f"\n\n{sidebar_md}"

            # 挂载联系方式与社区支持 (Email / Discord / GitHub / Twitter / 联系我们)
            if contacts_md:
                md_text += f"\n\n{contacts_md}"

            result["markdown"] = md_text.strip()

        return result
