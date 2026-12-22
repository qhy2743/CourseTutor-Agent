"""从本轮学习记录和教材准备错题讲解、报告与针对性练习。"""

import re
from dataclasses import dataclass, field

COURSES = {"C001": "数据结构", "C002": "操作系统"}
REPORT = re.compile(r"学习报告|学情|学得|学的怎么样|学习情况|学习进度|复习计划|复习建议|薄弱|弱项|针对性|个性化")
PRACTICE = re.compile(r"(?:出|做|来|给我|推荐)(?:几|些|[一二两三四五六七八九十\d]+)道|"
                      r"出题|做题|抽题|出点.{0,6}题|再练|练一练|刷题|针对性练习|针对性的练习")
NO_PRACTICE = re.compile(r"(?:不要|不用|无需|别|不想|先不|暂不).{0,4}(?:出题|出.{0,6}题|练习|刷题|做题)")
MISTAKES = re.compile(r"错题|做错的题|答错的题")


def mentioned_course(query):
    matches = [code for code, name in COURSES.items() if name in query or code in query.upper()]
    if len(matches) == 1:
        return matches[0]
    return None


def asks_for_practice(query):
    return bool(PRACTICE.search(query) and not NO_PRACTICE.search(query))


def requested_count(query):
    match = re.search(r"(\d+|[零一二两三四五六七八九十]+)\s*(?:道|题)", query)
    if not match:
        return 3
    number = match.group(1).replace("两", "二")
    if number.isdigit():
        return int(number) if len(number) <= 2 else 21
    digits = "零一二三四五六七八九"
    if len(number) == 1 and number in digits:
        return digits.index(number)
    if re.fullmatch("[一二]?十[一二三四五六七八九]?", number):
        tens, units = number.split("十")
        return digits.index(tens or "一") * 10 + digits.index(units or "零")
    return 21


@dataclass
class Review:
    course_id: str
    facts: dict = field(default_factory=dict)
    topics: list[str] = field(default_factory=list)

    def summary(self):
        """模型不可用时仍展示来自数据库的可核对结果。"""
        lines = [COURSES[self.course_id] + "学习记录"]
        mistakes = self.facts.get("get_mistakes")
        if isinstance(mistakes, list):
            lines.extend(f"{m['question_id']} {m['knowledge_name']} · {m['question']}（当时作答 {m['user_answer']}）"
                         for m in mistakes)
        elif mistakes:
            lines.append(mistakes)
        chapters = self.facts.get("get_chapter_report")
        if isinstance(chapters, list):
            lines.extend(f"{r['chapter']} · 答对 {r['correct']}/{r['attempts']}，正确率 {r['accuracy']:.1%}"
                         for r in chapters)
        elif chapters:
            lines.append(chapters)
        weak = self.facts.get("get_weak_points")
        if isinstance(weak, list):
            lines.append("建议优先复习 " + "、".join(self.topics[:3]) + "，先整理概念与易错条件，再通过练习自测。")
        elif weak:
            lines.append(weak)
        return "\n\n".join(lines)


def prepare_review(tools, course_id, query):
    """仅对明确的学情或错题请求预取数据。个人统计和排名由 SQLite 业务函数计算。"""
    review = Review(course_id)
    facts = review.facts
    params = {"course_id": course_id}
    if REPORT.search(query):
        profile = tools["get_student_info"].invoke({})
        if isinstance(profile, dict):
            facts["get_student_info"] = {key: profile[key] for key in ("learning_goal", "current_level", "major")}
        for name in ("get_chapter_report", "get_knowledge_report", "get_weak_points"):
            facts[name] = tools[name].invoke(params)
        weak = facts["get_weak_points"]
        if isinstance(weak, list):
            review.topics = [row["knowledge_name"] for row in weak]
    if MISTAKES.search(query):
        mistakes = tools["get_mistakes"].invoke(params)
        facts["get_mistakes"] = mistakes
        if isinstance(mistakes, list):
            review.topics = list(dict.fromkeys(row["knowledge_name"] for row in mistakes))
    if review.topics:
        facts["search_textbook"] = tools["search_textbook"].invoke(
            dict(params, query=review.topics[0], k=2)
        )
    return review
