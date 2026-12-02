from typing import Optional
from .core.models import OutputFormat
from .transformers.content import ContentTransformer


def html_to_markdown(html_content: str, base_url: Optional[str] = None, include_sidebar: bool = True) -> str:
    """
    将富文本与动态渲染 DOM 转换为结构化 Markdown，统一复用 ContentTransformer 核心管线。
    """
    if not html_content:
        return ""
    transformed = ContentTransformer.transform(
        html_content,
        formats=[OutputFormat.MARKDOWN],
        only_main_content=True,
        base_url=base_url,
        include_sidebar=include_sidebar,
    )
    return transformed.get("markdown", "")
