"""教材 OCR 文字层清洗。每次处理一页，保留代码缩进、公式和原始页序。"""

import re
from collections import Counter
from typing import Iterable, List, Optional


# 只匹配已确认的独立水印行。网址和正文粘在一起时保留整行。
_WATERMARK = re.compile(
    r"公众号[\[【]考研云分享[\]】]免费整理分享|大家网|(?:www\.)?topsage\.com|sage\.com",
    re.IGNORECASE,
)
_BOOK_HEADERS = {"计算机操作系统", "计算机操作累统"}
_CHAPTER = re.compile(r"第[一二三四五六七八九十百〇零0-9]+章[：:·]?[一-鿿]+")
# 页脚中常见的装饰点、OCR 误读的符号。普通整数只在页末判定。
_PAGE_NUMBER = re.compile(r"[·。•]?\s*(\d{1,3})\s*[·.。•°]?")
_DECORATED_NUMBER = re.compile(r"[·•]\s*\d{1,3}\s*[·•]?")
# 例如 OCR 把装饰点读成了 + 或 $。仅当数字符合本书的连续页序时才删除。
_OCR_FOOTER = re.compile(r"[·.。•+$]{0,2}\s*(\d{1,3})\s*[·.。•°+o]{0,2}")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b\ufeff]")
# 标题、列表、图表和算法的起始行不能接到上一段末尾。
_STRUCTURE = re.compile(
    r"第[一二三四五六七八九十百〇零0-9]+(?:章|节|篇|部分)|"
    r"\d+(?:[.．、)）]|\s)|[（(][一二三四五六七八九十0-9a-zA-Z]+[）)]|"
    r"[一二三四五六七八九十]+[、．.]|(?:算法|图|表|例|定义|定理|引理|习题)\s*\d|"
    r"(?:习题|小结|本章小结|目录|参考文献|内容简介|前言|计算机操作系统)$"
)
# 保留 OCR 中的全角代码标点，不尝试自动修正变量名或数学符号。
_CODE_OR_MATH = re.compile(
    r"^[#/]|//|/\*|\*/|[{}｛｝=<>≤≥≠∑∏∫√→←]|"
    r"\b(?:for|while|if|else|switch|case|return|struct|typedef|int|void|char|do)\b|"
    r"\b[A-Za-z_]\w*[(（][^()（）]*[)）]"
)


def _compact(line: str) -> str:
    return "".join(line.split())


def normalize_whitespace(text: str) -> str:
    """统一换行、去除控制字符和行尾空白，最多保留一个空行。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = _CONTROL.sub("", text).split("\n")
    text = "\n".join(line.rstrip() for line in lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip("\n")


def remove_watermarks(text: str) -> str:
    """过滤已知水印的独立行，保留正文中引用的网址。"""
    return "\n".join(
        line for line in text.split("\n")
        if not _WATERMARK.fullmatch(_compact(line))
    )


def remove_headers_footers(text: str, *, running_headers: Iterable[str] = (),
                           expected_page: Optional[int] = None, conservative: bool = False) -> str:
    """只检查页面首尾。可传入从同一本教材多页确认的重复章名。"""
    lines = text.strip("\n").split("\n")
    if len(lines) == 1:
        return "" if _DECORATED_NUMBER.fullmatch(lines[0].strip()) else text

    first = _compact(lines[0])
    if first in _BOOK_HEADERS or first in running_headers or _DECORATED_NUMBER.fullmatch(lines[0].strip()):
        lines.pop(0)
    if lines:
        last = lines[-1].strip()
        match = _OCR_FOOTER.fullmatch(last)
        if conservative:
            is_footer = _DECORATED_NUMBER.fullmatch(last)
        elif expected_page is not None:
            is_footer = match and int(match[1]) == expected_page
        else:
            is_footer = _PAGE_NUMBER.fullmatch(last)
        if is_footer:
            lines.pop()
    return "\n".join(lines).strip("\n")


def _is_prose(line: str) -> bool:
    if not line or line[0].isspace() or _STRUCTURE.match(line):
        return False
    return bool(re.search(r"[一-鿿]", line)) and not _CODE_OR_MATH.search(line)


def merge_broken_lines(text: str) -> str:
    """只拼接中文正文的续行，不跨空行、标题、代码或公式拼接。"""
    result = []
    for line in text.split("\n"):
        previous = result[-1] if result else ""
        # 短行可能是未编号的标题或图注，只在续行很明确时合并。
        continuation = (len(previous) >= 12 or previous.endswith(("，", "、"))
                        or re.match(r"[一-鿿]{1,2}(?:[，。！？、]|$)", line))
        if (continuation and _is_prose(previous) and _is_prose(line)
                and re.search(r"[一-鿿，、]$", previous)
                and re.match(r"[一-鿿，。！？、]", line)):
            result[-1] += line
        else:
            result.append(line)
    return "\n".join(result)


def _finish_page(text: str) -> str:
    return normalize_whitespace(merge_broken_lines(text))


def clean_textbook_text(text: str) -> str:
    """清洗一页原文。返回空字符串表示清洗后没有正文，由调用方决定如何处理。"""
    text = remove_watermarks(normalize_whitespace(text))
    return _finish_page(remove_headers_footers(text))


def clean_textbook_pages(pages: Iterable[str]) -> List[str]:
    """同一本教材按页序清洗。重复出现的章名保留首次，空页占位以免页码错位。"""
    pages = [remove_watermarks(normalize_whitespace(p)).strip("\n") for p in pages]
    first_lines = [_compact(p.partition("\n")[0]) for p in pages]
    counts = Counter(first_lines)
    offsets = Counter()
    for number, page in enumerate(pages, 1):
        match = _PAGE_NUMBER.fullmatch(page.rpartition("\n")[2].strip())
        if match:
            offsets[number - int(match[1])] += 1
    # 至少五页且超过半数页面符合相同偏移才采用，避免把公式当作页码。
    offset, votes = offsets.most_common(1)[0] if offsets else (0, 0)
    continuous = votes >= 5 and votes > len(pages) / 2
    seen = set()
    cleaned = []
    for number, (page, first) in enumerate(zip(pages, first_lines), 1):
        # 至少三页以相同章名开头才视为重复页眉，单页调用始终保留章名。
        # 整书看不到连续页序时，孤立的整数也可能是正文中的数据。
        body = remove_headers_footers(
            page, running_headers=seen,
            expected_page=number - offset if continuous else None,
            conservative=len(pages) >= 5 and not continuous,
        )
        cleaned.append(_finish_page(body))
        if counts[first] >= 3 and _CHAPTER.fullmatch(first):
            seen.add(first)
    return cleaned
