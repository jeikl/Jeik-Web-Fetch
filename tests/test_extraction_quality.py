"""通用提取质量回归测试：不针对特定网站或封闭语言表。"""

from jeik_web_fetch.core.classifier import ContentQualityClassifier
from jeik_web_fetch.core.models import OutputFormat
from jeik_web_fetch.transformers.content import (
    ContentTransformer,
    clean_raw_markdown,
    infer_code_language,
    is_raw_text_response,
)


def _md(html: str, only_main: bool = True) -> str:
    res = ContentTransformer.transform(
        html,
        formats=[OutputFormat.MARKDOWN],
        only_main_content=only_main,
    )
    return res["markdown"]


def test_raw_markdown_passthrough_preserves_indentation_and_cleans_fence_props():
    raw_md = (
        "# API Guide\n\n"
        "````yaml api-reference/openapi.json POST /v1/chat\n"
        "openapi: 3.1.0\n"
        "info:\n"
        "  title: Demo\n"
        "  license:\n"
        "    name: MIT\n"
        "````\n\n"
        "  ```python Python expandable\n"
        "  for i in range(3):\n"
        "      if i > 0:\n"
        "          print(i)\n"
        "  ```\n\n"
        "```json theme={\"theme\":{\"light\":\"light-plus\",\"dark\":\"dark-plus\"}}\n"
        "{\n"
        "  \"ok\": true\n"
        "}\n"
        "```\n"
    )
    assert is_raw_text_response("text/markdown; charset=utf-8", "https://example.com/a.md", raw_md)
    assert not is_raw_text_response("text/html", "https://example.com/llms.txt", "<!doctype html><html></html>")

    cleaned = clean_raw_markdown(raw_md)
    assert "````yaml\nopenapi: 3.1.0\ninfo:\n  title: Demo\n  license:\n    name: MIT\n````" in cleaned
    assert "  ```python\n  for i in range(3):\n      if i > 0:\n          print(i)\n  ```" in cleaned
    assert "```json\n{\n  \"ok\": true\n}\n```" in cleaned
    assert "theme=" not in cleaned
    assert "expandable" not in cleaned


def test_universal_language_metadata_and_inference_for_systems_languages():
    html = """
    <html><body><main>
      <div data-language="rust"><pre><code>fn main() {\n    println!("hi");\n}</code></pre></div>
      <pre><code class="language-c#">using System;\nclass App { static void Main() {} }</code></pre>
      <pre><code class="language-c++">#include &lt;iostream&gt;\nint main() { return 0; }</code></pre>
      <pre><code>#include &lt;stdio.h&gt;\nint main(void) {\n    printf("ok");\n    return 0;\n}</code></pre>
      <pre><code>pub fn add(a: i32) -&gt; i32 {\n    let mut x = a;\n    x\n}</code></pre>
    </main></body></html>
    """
    md = _md(html, only_main=False)
    assert "```rust\nfn main()" in md
    assert "```csharp\nusing System;" in md
    assert "```cpp\n#include <iostream>" in md
    assert "```c\n#include <stdio.h>" in md
    assert "```rust\npub fn add(" in md
    assert infer_code_language("server:\n  port: 8080\n  tls:\n    enabled: true\n") == "yaml"


def test_pre_recovers_br_and_plain_div_lines_while_stripping_gutters():
    html = """
    <html><body><main><pre>
      <button type="button">Copy</button>
      <div class="code-line-wrap"><span class="line-number">1</span><span>def hello():</span></div>
      <div class="code-line-wrap"><span class="line-number">2</span><span>    return "world"</span></div>
    </pre>
    <pre><code>line1<br>  line2<br>    line3</code></pre>
    </main></body></html>
    """
    md = _md(html, only_main=False)
    assert '```\ndef hello():\n    return "world"\n```' in md or '```python\ndef hello():\n    return "world"\n```' in md
    assert "Copy" not in md
    assert "line1\n  line2\n    line3" in md


def test_aria_ui_noise_buttons_and_hidden_dialogs_are_stripped():
    html = """
    <html><body>
      <header><nav><a href="/a">Home</a><a href="/b">Docs</a><a href="/c">Pricing</a></nav></header>
      <a href="#content">Skip to content</a>
      <main>
        <div id="table-of-contents"><a href="#s1">S1</a></div>
        <article>
          <h1>Guide</h1>
          <button type="button" aria-label="Copy Markdown">
            <span aria-hidden="true">Copy Markdown</span><span>Copy Markdown</span>
          </button>
          <p>Run <code>/connect</code> now.</p>
          <div data-slot="code-frame">
            <button type="button" data-slot="code-copy" aria-label="Copy code">
              <span data-slot="copy-labels" aria-hidden="true"><span>Copy</span><span>Copied</span><span>Failed</span></span>
            </button>
            <pre><code>/connect</code></pre>
          </div>
          <details open>
            <summary><p>显示 子属性</p></summary>
            <div><p>Inner property doc.</p></div>
          </details>
        </article>
      </main>
      <div role="dialog" aria-modal="true">
        <button type="button" data-slot="close"><span>Esc</span><span data-slot="sr-only">Close search</span><span>Cancel</span></button>
      </div>
    </body></html>
    """
    md = _md(html, only_main=True)
    assert "# Guide" in md
    assert "Inner property doc." in md
    assert "Copy Markdown" not in md
    assert "CopyCopiedFailed" not in md
    assert "EscClose searchCancel" not in md
    assert "显示 子属性" not in md
    assert "Skip to content" not in md


def test_nested_openapi_schema_preserves_child_fields_and_spacing():
    html = """
    <html><body><main><article>
      <h1>Create Chat</h1>
      <ul>
        <div class="openapi-schema__list-item">
          <div>
            <span class="openapi-schema__container">
              <strong class="openapi-schema__property">messages</strong>
              <span class="openapi-schema__name">object[]</span>
              <span class="openapi-schema__required">required</span>
            </span>
            <div><p>List of messages.</p></div>
            <ul>
              <div class="openapi-schema__list-item">
                <div>
                  <span class="openapi-schema__container">
                    <strong class="openapi-schema__property">role</strong>
                    <span class="openapi-schema__name">string</span>
                    <span class="openapi-schema__required">required</span>
                  </span>
                  <div><p>Role of sender.</p></div>
                </div>
              </div>
              <div class="openapi-schema__list-item">
                <div>
                  <span class="openapi-schema__container">
                    <strong class="openapi-schema__property">content</strong>
                    <span class="openapi-schema__name">string</span>
                    <span class="openapi-schema__nullable">nullable</span>
                  </span>
                  <div><p>Message text.</p></div>
                </div>
              </div>
            </ul>
          </div>
        </div>
      </ul>
      <div class="param-row"><strong>ori_question</strong><span>string</span><span>nullable</span></div>
    </article></main></body></html>
    """
    md = _md(html, only_main=True)
    assert "`messages` *(object[])* `[required]`" in md
    assert "`role` *(string)* `[required]`" in md
    assert "`content` *(string)* `[nullable]`" in md
    assert "Role of sender." in md
    assert "ori_question string nullable" in md
    assert "ori_questionstringnullable" not in md


def test_unhydrated_loading_classifier_catches_generic_loading_placeholders():
    html = (
        "<html><body><main><h1>Docs</h1>"
        + "<p>Long introductory text " * 40
        + "</p><div>Loading...</div></main></body></html>"
    )
    ok, _ = ContentQualityClassifier.evaluate_html(html, 200)
    assert not ok
