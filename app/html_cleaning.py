"""Small, explicit HTML policies for creator profiles and archived builds."""

from html import escape

import nh3


def clean_creator_bio(value: str) -> str:
    """Strip input markup, preserving text and newlines."""
    return nh3.clean(value, tags=set(), attributes={}, clean_content_tags=set(), link_rel=None)


def render_creator_bio(value: str) -> str:
    """Only line breaks generated here may reach the template as markup."""
    return nh3.clean(escape(value).replace("\n", "<br>"), tags={"br"}, attributes={}, link_rel=None)


def clean_build_text(value: str) -> str:
    """Retain only the archived editor's basic formatting and safe links."""
    return nh3.clean(
        value,
        tags={"p", "br", "strong", "em", "ul", "ol", "li", "h3", "h4", "blockquote", "span", "a"},
        attributes={"a": {"href"}, "span": {"class"}},
        url_schemes={"http", "https", "mailto"},
        clean_content_tags=set(),
        link_rel=None,
    )[:50000]
