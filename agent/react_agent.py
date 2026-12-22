"""课程助教。LangGraph 按学生和会话保存完整对话轮次，SQLite 负责长期成绩。"""

import json
import logging
import os
import re
from functools import cached_property
from pathlib import Path
from threading import Lock
from uuid import uuid4

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from agent.state import PracticeSession, TutorState
from agent.teaching import (
    MISTAKES, REPORT, asks_for_practice, mentioned_course, prepare_review, requested_count,
)
from agent.tools.agent_tools import build_course_tools, runtime_db_path
from agent.tools.middleware import teaching_messages
from utils.config_handler import agent_conf

logger = logging.getLogger(__name__)
ANSWER = re.compile(r"(?:我选|我选择|选|答案是|我的答案是)?\s*([A-Z]|正确|错误|对|错|是|否|√|×)[。.!！]?", re.I)
HISTORY_TURNS = 12


def format_question(question):
    lines = [f"{question['question_id']}  {question['question']}"]
    lines.extend(f"{label}. {text}" for label, text in question["options"].items())
    lines.append("请回复选项字母或对、错。")
    return "\n\n".join(lines)


class ReactAgent:
    def __init__(self, student_id=None, db_path=None, *, model=None, thread_id=None, checkpointer=None):
        if student_id is None:
            student_id = agent_conf["default_student_id"]
        if not isinstance(student_id, str) or not student_id.strip():
            raise ValueError("请先选择学生账号")
        self.student_id = student_id.strip()
        self.thread_id = thread_id or uuid4().hex#给每个会话分配唯一编号
        self.model = model
        self._turn_lock = Lock()
        path = Path(db_path or runtime_db_path()).resolve()
        # 显式复用检查点时，即使两个账号使用同名会话也必须隔离。
        key = json.dumps([str(path), self.student_id, self.thread_id])
        self.config = {"configurable": {"thread_id": key}}
        graph = StateGraph(TutorState)
        graph.add_node("teach", self._turn)
        graph.add_edge(START, "teach")
        graph.add_edge("teach", END)
        #将记忆组件绑定到agent上，每次执行图时，LangGraph 都可以根据 thread_id 获取对应的历史状态。
        self.graph = graph.compile(checkpointer=checkpointer if checkpointer is not None else MemorySaver())
        saved = self.graph.get_state(self.config).values
        self.db_path = path
        self._bind_session(saved.get("practice", {}))

    def _bind_session(self, snapshot):
        self._saved_practice = snapshot
        self.session = PracticeSession(**snapshot)
        tools = build_course_tools(self.db_path, self.student_id, session=self.session)
        self.tools = {t.name: t for t in tools}

    @cached_property
    def agent(self):
        model = self.model
        if model is None:
            from model.factory import chat_model
            model = chat_model
        return model.bind_tools([t for name, t in self.tools.items() if name != "check_answer"])

    def _show_current(self):
        step = self.session.current_question_index + 1
        return f"第 {step}/{len(self.session.questions)} 题\n\n" + format_question(self.session.current())

    def submit(self, answer, attempt_id):
        result = self.tools["check_answer"].invoke({"answer": answer, "attempt_id": attempt_id})
        if isinstance(result, str):
            return result
        verdict = "答对了" if result["is_correct"] else "答错了"
        lines = [f"{result['question_id']} {verdict}，参考答案为 {result['answer']}。"]
        if result["explanation"]:
            lines.append(result["explanation"])
        if result["next_question"]:
            lines.append(self._show_current())
        else:
            lines.append(f"本组练习已完成，共答 {result['answered_count']} 题，答对 {result['correct_count']} 题。")
        return "\n\n".join(lines)

    def execute_stream(self, query: str):
        query = query.strip()
        if not query:
            yield "请输入课程问题或练习要求。"
            return
        with self._turn_lock:
            result = self.graph.invoke({"query": query}, config=self.config)
        yield result["messages"][-1].content

    def _turn(self, state: TutorState):
        # 同一会话可能已被另一个实例续接，使用检查点中最新的待答题。
        if state.get("practice") and state["practice"] != self._saved_practice:
            self._bind_session(state["practice"])
        query = state["query"]
        history = state.get("messages", [])#读取历史对话，历史内容存储在列表里面
        course_id = mentioned_course(query) or state.get("course_id")
        pending = None
        request = query
        if state.get("pending_review") and re.fullmatch(
            r"(?:看|选|我选|就)?\s*(?:计算机操作系统|操作系统|数据结构(?:与算法)?|C00[12])[。！]?", query, re.I
        ):
            request = state["pending_review"] + "（" + query + "）"
        answer = ANSWER.fullmatch(query)
        if answer and self.session.awaiting_answer:
            course_id = self.session.course_id
            text = self.submit(answer.group(1), self.session.attempt_id)
        elif answer:
            text = "当前没有待答题，请先选择课程和知识点抽题。"
        elif not course_id and (REPORT.search(request) or MISTAKES.search(request)):
            pending = query
            text = "你想查看数据结构还是操作系统的学习情况？"
        else:
            text, course_id = self._teach(request, course_id, history)
        # 仅保存学生看到的消息，避免半截工具调用和原始检索内容进入后续对话。
        messages = [*history, HumanMessage(content=query), AIMessage(content=text)]
        self._saved_practice = self.session.snapshot()
        return {"messages": messages[-2 * HISTORY_TURNS:], "course_id": course_id,
                "practice": self._saved_practice, "pending_review": pending}

    def _teach(self, query, course_id, history):
        review = None
        if REPORT.search(query) or MISTAKES.search(query):
            review = prepare_review(self.tools, course_id, query)
        messages = teaching_messages(history, query, self.session, course_id, review)
        if self.model is None and not os.environ.get("DASHSCOPE_API_KEY"):
            text = "对话模型尚未配置，请在启动助教的环境中设置 DASHSCOPE_API_KEY。"
            if review:
                text = review.summary() + "\n\n" + text
        else:
            text, course_id = self._run_tools(messages, course_id, query, review)

        if review and asks_for_practice(query):
            if not review.topics:
                return text + "\n\n缺少可用于针对性练习的记录，请指定一个知识点。", course_id
            args = dict(course_id=review.course_id, topic=review.topics[0],
                        additional_topics=review.topics[1:], count=requested_count(query))
            rows = self.tools["get_questions"].invoke(args)
            question = self._show_current() if isinstance(rows, list) else rows
            return text + "\n\n" + question, review.course_id
        return text, course_id

    def _run_tools(self, messages, course_id, query, review):
        for _ in range(8):
            try:
                response = self.agent.invoke(messages)
            except Exception as exc:
                logger.exception("对话模型调用失败")
                fallback = "对话模型暂时不可用，请稍后重试。"
                return (review.summary() + "\n\n" + fallback if review else fallback), course_id
            if not response.tool_calls:
                return response.content or "请补充具体的课程或问题。", course_id
            messages.append(response)
            for call in response.tool_calls:
                name = call["name"]
                if name not in self.tools or name == "check_answer":
                    result = ToolMessage(content="判题由系统接收学生作答后执行，或请选择有效工具。",
                                         tool_call_id=call["id"])
                elif name == "get_questions" and review:
                    result = ToolMessage(content="本轮先给出分析和建议。学生要求的针对性练习由系统随后展示。",
                                         tool_call_id=call["id"])
                elif name == "get_questions" and self.session.awaiting_answer and not asks_for_practice(query):
                    result = ToolMessage(content="当前仍有待答题。请继续辅导，保留本组题目。",
                                         tool_call_id=call["id"])
                else:
                    previous = self.session.attempt_id
                    result = self.tools[name].invoke(call)
                    if name == "get_questions" and self.session.attempt_id != previous:
                        return self._show_current(), self.session.course_id
                    requested = call["args"].get("course_id")
                    if requested in ("C001", "C002") and not review:
                        course_id = requested
                messages.append(result)
        return "工具调用达到本轮上限，请缩小查询范围。", course_id
