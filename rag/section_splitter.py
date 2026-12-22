"""先按教材标题切开，再在各段内递归分块。每本书独立维护标题路径。"""

import re
from pathlib import Path

import yaml

from utils.path_tool import get_abs_path


_CHAPTER = re.compile(r"第([一二三四五六七八九十百零〇\d]+)章[：:]?([\w、]{1,30})")
_SECTION = re.compile(r"(\d{1,2})[.．](\d{1,2})(?:[.．](\d{1,2}))?[.．:：]*(.+)")
_NUMBERS = "一 二 三 四 五 六 七 八 九 十 十一 十二".split()


def load_profiles():
    path = Path(get_abs_path("config/textbook_headings.yaml"))
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def section_heading(line, chapter_no):
    """识别单行节标题，拒绝图号引用、列表、公式和其他章的数字。"""
    text = "".join(line.split()).lstrip("*＊")
    match = _SECTION.fullmatch(text)
    if not match:
        return None
    chapter, section, sub, title = match.groups()
    if chapter_no and int(chapter) != chapter_no:
        return None
    if (not re.search(r"[一-鿿]", title) or len(title) > 56
            or re.search(r"[。；;？！?!={}<>：:]|所示|如图|节中|图\d", title)
            or title.startswith(("描述在", "中的算法", "所描述"))
            or re.match(r"[\d.．、)）]", title)):
        return None
    number = f"{chapter}.{section}"
    if sub:
        number += "." + sub
    return number, title


class HeadingTracker:
    """按 PDF 页序使用。当前版本保留页边界，只传递标题，不拼接跨页正文。"""

    def __init__(self, profile=None):
        self.profile = profile or {}
        self.starts = sorted(self.profile.get("chapters", {}))
        self.chapter_no = 0
        self.chapter = self.section = self.subsection = ""
        self.part = "body"

    def _enter_chapter(self, number, title):
        self.chapter_no = number
        label = _NUMBERS[number - 1] if 1 <= number <= len(_NUMBERS) else str(number)
        self.chapter = f"第{label}章 {title}"
        self.section = self.subsection = ""
        self.part = "body"

    def _start_page(self, page):
        if not self.starts:
            return
        if page < self.starts[0] or page >= self.profile["back_matter"]:
            self.part = "front_matter" if page < self.starts[0] else "back_matter"
            self.chapter = self.section = self.subsection = ""
            return
        number = sum(start <= page for start in self.starts)
        if number != self.chapter_no:
            self._enter_chapter(number, self.profile["chapters"][self.starts[number - 1]])

    def _heading(self, page, line):
        compact = "".join(line.split())
        chapter = _CHAPTER.fullmatch(compact)
        if chapter:
            # 已校对的版本以章首页为准，防止重复页眉或 OCR 错字重置小节。
            if self.starts:
                return None
            label, title = chapter.groups()
            if label.isdigit():
                number = int(label)
            elif label in _NUMBERS:
                number = _NUMBERS.index(label) + 1
            else:
                return None
            if number > self.chapter_no:
                self._enter_chapter(number, title)
                return 1
            return None

        if self.part != "body":
            return None
        if (compact == "习题" or
                (page in self.profile.get("exercises", []) and re.match(r"1[.：]", compact))):
            self.part = "exercises"
            self.section = self.subsection = ""
            return 2

        correction = self.profile.get("corrections", {}).get(page)
        if correction and line.strip().startswith(correction[0]):
            line = correction[1]
        if not line.lstrip("*＊ \t")[:1].isdigit():
            return None
        for source, target in self.profile.get("title_aliases", {}).items():
            if line.strip().startswith(source):
                line = target
                break

        heading = section_heading(line, self.chapter_no)
        if not heading:
            return None
        number, title = heading
        current = self.section.split(" ")[0]
        if current and int(number.split(".")[1]) < int(current.split(".")[1]):
            return None
        label = number + " " + title
        if number.count(".") == 1:
            self.section, self.subsection = label, ""
            return 2
        parent = number.rsplit(".", 1)[0]
        if not self.section.startswith(parent + " "):
            # 缺失父标题时只保留可确定的编号，不沿用上一节名称。
            self.section = parent
        self.subsection = label
        return 3

    def split_page(self, page, text):
        """返回连续原文及章节路径。连续的父子标题与第一段正文放在一起。"""
        self._start_page(page)
        spans = []
        start = offset = 0
        previous_level = 0
        has_body = False
        for line in text.splitlines(keepends=True):
            before = self.metadata()
            level = self._heading(page, line)
            if level:
                if has_body or level <= previous_level:
                    spans.append((text[start:offset], before))
                    start = offset
                previous_level = level
                has_body = False
            # 页眉紧接新节时，随新节保留，避免产生仅含一行页眉的向量。
            elif line.strip() and not (
                self.starts and not has_body and _CHAPTER.fullmatch("".join(line.split()))
            ):
                has_body = True
            offset += len(line)
        if text[start:].strip():
            spans.append((text[start:], self.metadata()))
        return spans

    def metadata(self):
        return dict(chapter=self.chapter, section=self.section, subsection=self.subsection,
                    content_type=self.part)
