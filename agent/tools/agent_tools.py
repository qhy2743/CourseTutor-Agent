"""每个学生会话单独创建一组 LangChain 工具，只有 check_answer 会写入作答记录。"""

import os
import shutil
import tempfile
import time
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field

from agent.state import PracticeSession
from agent.tools.middleware import course_tool
from database import practice
from utils.config_handler import agent_conf, chroma_conf
from utils.path_tool import get_abs_path

Course = Literal["C001", "C002"]
Count = Annotated[int, Field(strict=True, ge=1, le=20)]


def runtime_db_path() -> Path:
    """首次启动时在本地初始化运行库，多个会话同时启动也不会覆盖已有数据。"""
    override = os.environ.get("COURSE_TUTOR_DB")
    path = Path(override or agent_conf["database_path"]).expanduser()
    if not path.is_absolute():
        path = Path(get_abs_path(str(path)))
    if override or path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent) as temp:
        with practice.DB.open("rb") as source:
            shutil.copyfileobj(source, temp)
        temp.flush()
        try:
            os.link(temp.name, path)
        except FileExistsError:
            pass
    return path


def nonempty(value):
    if not value.strip():
        raise ValueError("关键词、章节或问题不能为空")
    return value.strip()


@lru_cache(maxsize=1)
def textbook_service():
    from rag.rag_service import RagSummarizeService
    return RagSummarizeService()


@course_tool
def search_textbook(query: str, course_id: Course, k: Count = chroma_conf["k"]):
    """只读检索指定课程的教材。输入问题和返回数量，返回教材原文、书名、章节和 PDF 页码。"""
    query = nonempty(query)
    try:
        service = textbook_service()
        documents = service.retrieve_textbook(query, course_id, k)
        return service.format_results(documents) or "教材中没有匹配内容，请换个关键词。"
    except Exception as exc:
        raise ValueError("教材检索暂时不可用，请检查已发布的向量库和向量模型配置。") from exc


def build_course_tools(db_path: str | Path, student_id: str, *, session=None):
    """db_path 和 student_id 来自应用配置与已选账号，模型只能提供业务参数。"""
    if not isinstance(student_id, str) or not student_id.strip():
        raise ValueError("请先选择学生账号")
    student_id = student_id.strip()
    session = session or PracticeSession()
    if session.student_id and session.student_id != student_id:
        raise ValueError("练习会话与当前学生不匹配")
    session.student_id = student_id

    def student_query(func, *args, **kwargs):
        with closing(practice.connect(db_path)) as db:
            practice.get_student_profile(db, student_id)
            return func(db, student_id, *args, **kwargs)

    @course_tool
    def get_student_info():
        """只读查询当前学生的姓名、专业、学历、学习目标和基础水平。"""
        with closing(practice.connect(db_path)) as db:
            return practice.get_student_profile(db, student_id)

    @course_tool
    def get_courses():
        """只读查询课程列表，返回课程编号、名称、简介和章节数。"""
        with closing(practice.connect(db_path)) as db:
            return practice.list_courses(db) or "尚未配置课程。"

    @course_tool
    def get_knowledge_points(course_id: Course, chapter: str | None = None):
        """只读查询课程知识结构，可按完整章节名筛选，返回知识点编号、名称、层级和难度。"""
        if chapter is not None:
            chapter = nonempty(chapter)
        with closing(practice.connect(db_path)) as db:
            return practice.list_knowledge_points(db, course_id, chapter) or "没有匹配的章节或知识点。"

    @course_tool
    def get_questions(course_id: Course, topic: str, count: Count = 3,
                      additional_topics: list[str] | None = None):
        """按章节或知识点关键词抽取 1 至 20 道单选或判断题。开启新练习，替换当前题组。
        主知识点题量不足时依次补充 additional_topics 的题。首题含作答编号，抽题时不写成绩。
        """
        with session.lock:
            topics = [nonempty(topic), *(nonempty(t) for t in (additional_topics or []))]
            found = {}
            with closing(practice.connect(db_path)) as db:
                practice.get_student_profile(db, student_id)
                for keyword in dict.fromkeys(topics):
                    for row in practice.draw_questions(db, student_id, course_id, keyword, count):
                        found[row["question_id"]] = row
                        if len(found) == count:
                            break
                    if len(found) == count:
                        break
            rows = list(found.values())
            if not rows:
                return "没有匹配的练习题，请换用章节或知识点关键词。"
            first = session.start(rows, course_id)
            return [first, *rows[1:]]

    @course_tool
    def check_answer(answer: str, attempt_id: str):
        """仅在学生明确作答后调用。传入答案和当前题的 attempt_id，判分并写入一次作答。
        返回题号、正误、参考答案、解析和下一道待答题。过期或已提交的编号会被拒绝。
        """
        with session.lock:
            if not session.awaiting_answer:
                return "当前没有待答题，可能已提交。请先抽题。"
            if attempt_id != session.attempt_id:
                return "作答编号已失效或已提交，请回答当前题。"
            question_id = session.current_question_id
            elapsed = int(time.monotonic() - session.started)
            with closing(practice.connect(db_path)) as db:
                result = practice.submit_answer(
                    db, student_id, question_id, answer, elapsed, attempt_id=session.attempt_id
                )
            next_question = session.advance(result["is_correct"])
            return dict(result, question_id=question_id, next_question=next_question,
                        answered_count=session.answered_count, correct_count=session.correct_count)

    @course_tool
    def get_mistakes(course_id: Course, limit: Count = 5):
        """只读查询当前学生在指定课程最近的错误作答，含后来已答对的历史错题。"""
        records = student_query(practice.recent_mistakes, course_id, limit, with_feedback=True)
        # 判断题仅凭“上次选错了什么”就能反推答案，待答期间整条记录暂缓展示。
        with session.lock:
            pending = set(session.question_queue[session.current_question_index:])
        if any(record["question_id"] in pending for record in records):
            records = [record for record in records if record["question_id"] not in pending]
            if not records:
                return "最近的错题正在本组练习中，请完成后查看解析。"
        return records or "当前课程暂无错题记录。"

    @course_tool
    def get_chapter_report(course_id: Course):
        """只读查询当前学生的章节作答次数、答对次数、正确率和掌握度。"""
        return student_query(practice.chapter_report, course_id) or "当前课程暂无练习记录。"

    @course_tool
    def get_knowledge_report(course_id: Course, chapter: str | None = None):
        """只读查询已练知识点的作答次数、正确率、掌握度和最近练习时间。可按完整章节名筛选。"""
        if chapter is not None:
            chapter = nonempty(chapter)
        return student_query(practice.knowledge_report, course_id, chapter) or "指定范围暂无知识点练习记录。"

    @course_tool
    def get_weak_points(course_id: Course, min_attempts: Annotated[int, Field(strict=True, ge=1)] = 3,
                        threshold: Annotated[float, Field(ge=0, le=1)] = 0.6, limit: Count = 5):
        """只读查询薄弱知识点。筛选作答达到 min_attempts 次且正确率低于 threshold 的知识点，
        按正确率从低到高返回最多 limit 个。默认至少作答 3 次且正确率低于 0.6。
        """
        return student_query(
            practice.weak_knowledge_points, course_id, min_attempts, threshold, limit
        ) or "暂无符合练习次数和正确率条件的薄弱知识点。"

    return [
        search_textbook, get_student_info, get_courses, get_knowledge_points, get_questions,
        check_answer, get_mistakes, get_chapter_report, get_knowledge_report, get_weak_points,
    ]
