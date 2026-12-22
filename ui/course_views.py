"""课程页面只管理展示状态。出题、判题和统计复用现有工具与业务函数。"""

import json
import time
from dataclasses import dataclass, field
from html import escape
from uuid import uuid4

import streamlit as st
from langchain_core.callbacks import BaseCallbackHandler

from agent.react_agent import ANSWER, ReactAgent
from agent.state import PracticeSession
from agent.tools.agent_tools import build_course_tools
from database import practice


@dataclass
class Quiz:
    session: PracticeSession = field(default_factory=PracticeSession)
    feedback: dict | None = None
    requested: int = 1


@dataclass
class Workspace:
    student: str
    name: str
    course_code: str
    course_label: str
    key: str = field(default_factory=lambda: uuid4().hex)
    agent: ReactAgent | None = None
    history: list = field(default_factory=list)
    pending: str | None = None
    drill: Quiz = field(default_factory=Quiz)
    retry: Quiz | None = None

    def reset_chat(self):
        self.agent = None
        self.history.clear()
        self.pending = None


def switch_page(page):
    st.session_state.page = page


def ask_tutor(workspace, prompt):
    workspace.pending = prompt
    switch_page("知识问答")


class TextbookSources(BaseCallbackHandler):
    """收集本轮工具已经返回的教材片段，避免为展示出处再次检索。"""

    def __init__(self):
        self.items = {}

    def on_tool_end(self, output, **kwargs):
        rows = getattr(output, "content", output)
        if isinstance(rows, str):
            try:
                rows = json.loads(rows)
            except ValueError:
                return
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict) and {"book_name", "pdf_page", "content", "chunk_id"} <= row.keys():
                    self.items[row["chunk_id"]] = row


def chat_turn(workspace, path, prompt):
    if workspace.agent is None:
        workspace.agent = ReactAgent(workspace.student, path)
    agent = workspace.agent
    collector = TextbookSources()
    # 检索工具由多个会话共享，在当前实例上挂接独立的回调。
    tool = agent.tools["search_textbook"]
    agent.tools["search_textbook"] = tool.model_copy(update={"callbacks": [collector]})
    try:
        query = prompt if ANSWER.fullmatch(prompt.strip()) else f"当前课程为{workspace.course_label}。\n{prompt}"
        text = "".join(agent.execute_stream(query))
        return text, list(collector.items.values())
    finally:
        agent.tools["search_textbook"] = tool


def render_message(role, text, sources):
    with st.chat_message(role):
        st.markdown(text)
        if sources:
            pages = {(s["book_name"], s["pdf_page"]) for s in sources}
            with st.expander(f"教材来源 · {len(pages)} 页"):
                for source in sources:
                    st.markdown(f"**《{source['book_name']}》 · PDF 第 {source['pdf_page']} 页**")
                    section = " / ".join(source[k] for k in ("chapter", "section", "subsection") if source.get(k))
                    if section:
                        st.caption(section)
                    st.text(source["content"])


def welcome(workspace):
    if workspace.course_code == "C001":
        examples = ["栈和队列的出入顺序有什么区别？", "举例说明二叉树的三种遍历方式", "如何计算算法的时间复杂度？"]
        nodes = ["8", "4", "12", "2", "6", "10", "14"]
    else:
        examples = ["进程与线程有什么区别？", "举例讲解死锁产生的四个必要条件", "用一道例题解释页面置换算法"]
        nodes = ["P0", "P1", "P2", "P3", "P4", "P5", "P6"]
    diagram = "".join(f'<span>{node}</span>' for node in nodes)
    st.markdown(
        f'<section class="welcome"><div><h2>{escape(workspace.name)}，今天想学什么？</h2>'
        f'<p>可以从一个概念开始，也可以带着题目来问。</p></div>'
        f'<div class="tree" aria-hidden="true">{diagram}</div></section>', unsafe_allow_html=True,
    )
    with st.container(key="suggestions"):
        st.markdown("#### 试试这样问")
        for icon, question in zip(("compare_arrows", "lightbulb", "calculate"), examples):
            st.button(question, icon=f":material/{icon}:", on_click=ask_tutor,
                      args=(workspace, question), use_container_width=True)


def chat(workspace, db, path):
    if not workspace.history and not workspace.pending:
        welcome(workspace)
    for message in workspace.history:
        render_message(*message)
    prompt = st.chat_input(f"向助教提问 · {workspace.course_label}", key=f"input_{workspace.key}")
    prompt = workspace.pending or prompt
    if prompt and prompt.strip():
        workspace.pending = None
        workspace.history.append(("user", prompt, []))
        with st.spinner("助教正在整理回答…"):
            text, sources = chat_turn(workspace, path, prompt)
        workspace.history.append(("assistant", text, sources))
        st.rerun()


def question_text(question):
    st.caption(f"{question['question_id']}　·　{question['knowledge_name']}")
    st.markdown(question["question"])


def render_quiz(quiz, workspace, path, *, retry=False):
    session = quiz.session
    total = len(session.questions)
    with st.container(border=True):
        col, score = st.columns([3, 1])
        index = session.answered_count + int(quiz.feedback is None)
        col.markdown(f"**{'错题重练' if retry else '专项练习'}　{index} / {total}**")
        score.caption(f"已答对 {session.correct_count} 题")
        st.progress(session.answered_count / total)
        if total < quiz.requested:
            st.caption(f"当前知识点有 {total} 道可练题，本组已全部选入。")
        if quiz.feedback:
            feedback = quiz.feedback
            q = session.questions[session.answered_count - 1]
            question_text(q)
            for label, text in q["options"].items():
                st.markdown(f"{label}. {text}")
            display = st.success if feedback["is_correct"] else st.error
            verdict = "回答正确" if feedback["is_correct"] else "回答有误"
            display(f"{verdict}　你的答案 {feedback['selected']}　·　参考答案 {feedback['answer']}")
            st.markdown("**答案解析**")
            st.markdown(feedback["explanation"] or "题库暂未收录这道题的解析。")
            if session.awaiting_answer:
                if st.button("下一题", type="primary", icon=":material/arrow_forward:"):
                    quiz.feedback = None
                    session.started = time.monotonic()
                    st.rerun()
            else:
                st.markdown(f"本组已完成，答对 **{session.correct_count}/{total}** 题，"
                            f"正确率 **{session.correct_count / total:.0%}**。")
                if retry:
                    if st.button("返回错题", icon=":material/arrow_back:"):
                        workspace.retry = None
                        st.rerun()
                else:
                    st.button("查看学习报告", on_click=switch_page, args=("学习报告",))
            return

        current = session.current()
        question_text(current)
        is_judgment = current["question_type"] == "true_false"
        options = current["options"]
        labels = ["正确", "错误"] if is_judgment else list(options)
        token = current["attempt_id"]
        selected = st.radio("判断题" if is_judgment else "单选题", labels, index=None,
                            format_func=lambda key: key if is_judgment else f"{key}.  {options[key]}",
                            key=f"answer_{token}")
        if st.button("提交答案", type="primary", key=f"submit_{token}", disabled=selected is None):
            tools = build_course_tools(path, workspace.student, session=session)
            check = next(t for t in tools if t.name == "check_answer")
            result = check.invoke({"answer": selected, "attempt_id": token})
            if isinstance(result, str):
                st.error(result)
            else:
                quiz.feedback = dict(result, selected=selected)
                st.rerun()


def exercise(workspace, db, path):
    points = practice.list_knowledge_points(db, workspace.course_code)
    topics = [p for p in points if p["parent_id"]]
    if not topics:
        st.info("这门课程还没有可选的知识点。")
        return
    with st.container(border=True):
        st.markdown("#### 练习设置")
        chapter_col, topic_col, size_col = st.columns([3, 4, 2])
        chapter = chapter_col.selectbox("章节", list(dict.fromkeys(p["chapter"] for p in topics)),
                                        key=f"chapter_{workspace.key}")
        names = [p["knowledge_name"] for p in topics if p["chapter"] == chapter]
        topic = topic_col.selectbox("知识点", names, key=f"topic_{workspace.key}_{chapter}")
        count = size_col.number_input("题目数量", min_value=1, max_value=20, value=3, step=1)
        active = workspace.drill.session.awaiting_answer
        if st.button("替换当前题组" if active else "开始练习", icon=":material/play_arrow:",
                     type="secondary" if active else "primary"):
            quiz = Quiz(requested=count)
            tools = build_course_tools(path, workspace.student, session=quiz.session)
            draw = next(t for t in tools if t.name == "get_questions")
            rows = draw.invoke({"course_id": workspace.course_code, "topic": topic, "count": count})
            if isinstance(rows, str):
                st.info(rows)
            else:
                workspace.drill = quiz
                st.rerun()
    if workspace.drill.session.questions:
        render_quiz(workspace.drill, workspace, path)


def mistake_rows(workspace, db):
    # 页面需要完整历史和原题选项，按作答编号区分同一道题的多次错误记录。
    records = db.execute("""
        SELECT a.record_id, a.user_answer, a.answer_time, p.question_id, p.course_id,
               p.knowledge_name, p.question_type, p.question, p.options_json,
               q.answer_json, q.explanation
        FROM answer_record a JOIN practice_pool p USING(question_id)
        JOIN question q USING(question_id)
        WHERE a.student_id=? AND p.course_id=? AND a.is_correct=0
        ORDER BY a.answer_time DESC, a.rowid DESC
    """, (workspace.student, workspace.course_code))
    return [dict(row) for row in records]


def mistakes(workspace, db, path):
    if workspace.retry:
        if workspace.retry.session.awaiting_answer and st.button("退出重练", icon=":material/arrow_back:"):
            workspace.retry = None
            st.rerun()
        render_quiz(workspace.retry, workspace, path, retry=True)
        return
    records = mistake_rows(workspace, db)
    if not records:
        st.info("当前课程暂无历史错题。")
        st.button("去专项练习", on_click=switch_page, args=("专项练习",))
        return
    sessions = [workspace.drill.session]
    if workspace.agent:
        sessions.append(workspace.agent.session)
    pending = {qid for s in sessions for qid in s.question_queue[s.current_question_index:]}
    available = [r for r in records if r["question_id"] not in pending]
    if len(available) < len(records):
        st.caption("当前题组中的待答题将在提交后显示。")
    if not available:
        return
    st.caption("按作答时间倒序排列，保留后来已答对的历史记录。")
    filters, pager = st.columns([3, 1])
    names = sorted({r["knowledge_name"] for r in available})
    topic = filters.selectbox("知识点筛选", ["全部知识点", *names], key=f"filter_{workspace.key}")
    if topic != "全部知识点":
        available = [r for r in available if r["knowledge_name"] == topic]
    pages = (len(available) + 4) // 5
    page = pager.selectbox("页码", range(1, pages + 1), format_func=lambda i: f"{i} / {pages}",
                           key=f"page_{workspace.key}_{topic}")
    st.caption(f"共 {len(available)} 次错误作答")
    for row in available[(page - 1) * 5:page * 5]:
        with st.container(border=True):
            question_text(row)
            options = json.loads(row["options_json"])
            for label, text in options.items():
                st.markdown(f"{label}. {text}")
            when = row["answer_time"][:16].replace("T", " ")
            st.caption(f"{when}　·　当时作答 {row['user_answer']}")
            with st.expander("查看参考答案和解析"):
                st.markdown(f"**参考答案　{json.loads(row['answer_json'])}**")
                st.markdown(row["explanation"] or "题库暂未收录解析。")
            retry, explain = st.columns(2)
            if retry.button("重新练习", key=f"retry_{row['record_id']}", icon=":material/refresh:",
                            use_container_width=True):
                # 只将题干、题型和选项交给练习状态。判题由现有工具根据原题编号完成。
                question = {key: row[key] for key in ("question_id", "question_type", "course_id",
                                                       "question", "knowledge_name")}
                quiz = Quiz()
                quiz.session.start([dict(question, options=options)], workspace.course_code)
                workspace.retry = quiz
                st.rerun()
            prompt = (f"请结合教材讲解「{row['knowledge_name']}」。这道题问的是“{row['question']}”"
                      f"。选项为 {options or '判断正误'}。我当时选了 {row['user_answer']}，请分析错误原因和判断方法。")
            explain.button("请助教讲解", key=f"explain_{row['record_id']}", icon=":material/forum:",
                           use_container_width=True, on_click=ask_tutor, args=(workspace, prompt))


def report(workspace, db, path):
    chapters = practice.chapter_report(db, workspace.student, workspace.course_code)
    if not chapters:
        st.info("完成本课程的第一次练习后，这里会显示正确率、章节掌握度和复习建议。")
        st.button("去专项练习", on_click=switch_page, args=("专项练习",))
        return
    total = sum(c["attempts"] for c in chapters)
    correct = sum(c["correct"] for c in chapters)
    count = sum(c["distinct_questions"] for c in chapters)
    metrics = [("累计作答", total), ("已练题目", count), ("答对次数", correct), ("正确率", f"{correct / total:.1%}")]
    cards = "".join(f"<div><span>{label}</span><strong>{value}</strong></div>" for label, value in metrics)
    st.markdown(f'<div class="metrics">{cards}</div>', unsafe_allow_html=True)

    with st.container(border=True):
        st.markdown("#### 章节掌握度")
        st.caption("仅展示已练章节。掌握度按（答对次数 + 1）÷（作答次数 + 2）估算。")
        for row in chapters:
            score = row["mastery_score"]
            color = "amber" if score < 0.6 else "green"
            st.markdown(
                f'<div class="performance"><div><b>{escape(row["chapter"])}</b>'
                f'<span>答对 {row["correct"]}/{row["attempts"]}　·　正确率 {row["accuracy"]:.1%}</span></div>'
                f'<div class="track"><i class="{color}" style="width:{score:.2%}"></i></div>'
                f'<strong>{score:.1%}</strong></div>', unsafe_allow_html=True,
            )

    weak = practice.weak_knowledge_points(db, workspace.student, workspace.course_code)
    with st.container(border=True):
        st.markdown("#### 薄弱知识点")
        st.caption("按正确率升序展示最多 5 项，每项至少作答 3 次且正确率低于 60%。")
        if weak:
            for row in weak:
                st.markdown(f"**{row['knowledge_name']}**　·　答对 {row['correct']}/{row['attempts']}　·　"
                            f"正确率 {row['accuracy']:.1%}")
        else:
            st.markdown("当前没有符合筛选条件的知识点。")
    st.markdown("#### 复习建议")
    if weak:
        priority = "、".join(r["knowledge_name"] for r in weak[:2])
        st.markdown(f"优先复习 **{priority}**。先回顾这部分的历史错题，再做一组专项练习，核对每一道题的解析。")
    else:
        st.markdown(f"从 **{chapters[0]['chapter']}** 开始巩固，再尝试练习次数较少的知识点。")
    st.button("请助教制定复习计划", icon=":material/auto_awesome:", on_click=ask_tutor,
              args=(workspace, "请结合我的学习目标、章节表现和薄弱知识点，制定一份具体的复习计划。"))
