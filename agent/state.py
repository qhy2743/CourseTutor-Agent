"""每个学生会话独立的对话检查点与练习状态。"""

import time
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from threading import RLock
from typing import TypedDict
from uuid import uuid4

from langchain_core.messages import BaseMessage


class TutorState(TypedDict, total=False):
    query: str  #学生输入
    messages: list[BaseMessage] #历史对话
    practice: dict      #当前联系状态
    course_id: str | None       #当前讨论的课程
    pending_review: str | None


@dataclass
class PracticeSession:
    student_id: str = ""
    course_id: str | None = None
    current_topic: str | None = None
    questions: list[dict] = field(default_factory=list)
    answered_count: int = 0
    correct_count: int = 0
    attempt_id: str | None = None
    started: float = 0.0

    def __post_init__(self):
        # 锁只在进程中使用，不写入检查点。
        self.lock = RLock()

    @property
    def current_question_index(self):
        return self.answered_count

    @property
    def awaiting_answer(self):
        return self.current_question_index < len(self.questions)

    @property
    def question_queue(self):
        return [q["question_id"] for q in self.questions]

    @property
    def current_question_id(self):
        if self.awaiting_answer:
            return self.questions[self.current_question_index]["question_id"]
        return None

    def snapshot(self):
        return asdict(self)

    def start(self, questions, course_id):
        self.course_id = course_id
        self.questions = deepcopy(questions)
        self.answered_count = self.correct_count = 0
        return self._activate()

    def advance(self, correct):
        self.answered_count += 1
        self.correct_count += int(correct)
        return self._activate()

    def _activate(self):
        if self.awaiting_answer:
            self.current_topic = self.questions[self.current_question_index]["knowledge_name"]
        self.attempt_id = uuid4().hex if self.awaiting_answer else None
        self.started = time.monotonic()
        return self.current()

    def current(self):
        with self.lock:
            if not self.awaiting_answer:
                return None
            row = deepcopy(self.questions[self.current_question_index])
            return dict(row, attempt_id=self.attempt_id)
