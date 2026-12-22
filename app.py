"""运行方式：在项目根目录执行 streamlit run app.py。"""

import sqlite3
from contextlib import closing
from html import escape
from pathlib import Path

import streamlit as st

from agent.tools.agent_tools import runtime_db_path
from database import practice
from ui.course_views import Workspace, chat, exercise, mistakes, report, switch_page


PAGES = {
    "知识问答": ("forum", chat),
    "专项练习": ("edit_note", exercise),
    "我的错题": ("bookmarks", mistakes),
    "学习报告": ("bar_chart", report),
}


def sidebar(db):
    students = dict(db.execute("SELECT student_id, student_name FROM student ORDER BY student_id"))
    courses = {row["course_id"]: row["course_name"] for row in practice.list_courses(db)}
    if not students or not courses:
        st.info("请先在学习数据库中导入学生和课程信息。")
        st.stop()

    with st.sidebar:
        st.markdown('<div class="brand"><span>&gt;_</span>计算机课程助教</div>', unsafe_allow_html=True)
        student = st.selectbox("模拟学生", list(students), format_func=lambda sid: f"{sid}  {students[sid]}",
                               key="student")
        if st.session_state.get("active_student") != student:
            st.session_state.active_student = student
            st.session_state.workspaces = {}
            st.session_state.page = "知识问答"

        course = st.selectbox("当前课程", list(courses), index=list(courses).index("C002") if "C002" in courses else 0,
                              format_func=courses.get, key="course")
        profile = practice.get_student_profile(db, student)
        st.caption(f"学习目标 · {profile['learning_goal']}　｜　{profile['current_level']}")
        st.divider()
        for title, (icon, _) in PAGES.items():
            active = title == st.session_state.page
            st.button(title, icon=f":material/{icon}:", type="primary" if active else "secondary",
                      key=f"nav_{icon}", use_container_width=True, on_click=switch_page, args=(title,))

    if course not in st.session_state.workspaces:
        st.session_state.workspaces[course] = Workspace(student, profile["student_name"], course, courses[course])
    return st.session_state.workspaces[course]


def main():
    st.set_page_config(page_title="计算机课程助教", layout="wide", initial_sidebar_state="expanded")
    stylesheet = Path(__file__).with_name("ui").joinpath("styles.css").read_text(encoding="utf-8")
    st.markdown(f"<style>{stylesheet}</style>", unsafe_allow_html=True)

    try:
        path = runtime_db_path()
        with closing(practice.connect(path)) as db:
            workspace = sidebar(db)
            page = st.session_state.page
            with st.container(key="page_header"):
                left, right = st.columns([3, 1], vertical_alignment="center")
                left.markdown(f'<div class="course-label">{escape(workspace.course_code)} · '
                              f'{escape(workspace.course_label)}</div>', unsafe_allow_html=True)
                left.title(page)
                if page == "知识问答":
                    right.button("新建会话", icon=":material/add:", on_click=workspace.reset_chat,
                                 use_container_width=True)
            PAGES[page][1](workspace, db, path)
    except (OSError, sqlite3.Error):
        st.error("无法访问学习数据库，请检查 COURSE_TUTOR_DB 路径和运行库权限。")


main()
