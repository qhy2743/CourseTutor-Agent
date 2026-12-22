"""课程工具的参数检查、错误提示和调用日志。"""

import json
import logging
import sqlite3
from functools import wraps

from langchain_core.tools import ToolException, tool
from langchain_core.messages import HumanMessage, SystemMessage

from utils.prompt_loader import load_report_prompts, load_system_prompts

logger = logging.getLogger(__name__)


def teaching_messages(history, query, session, course_id, review):
    """通义千问只接收一条系统消息。只带入完整对话轮次及当前需要的业务数据。"""
    context = [load_system_prompts()]
    if course_id:
        context.append(f"当前讨论课程 {course_id}。")
    current = session.current()
    if current:
        visible = {key: current[key] for key in ("question_id", "question", "options", "course_id")}
        context.append("当前待答题 " + json.dumps(visible, ensure_ascii=False))
    if session.questions:
        context.append(f"本组共 {len(session.questions)} 题，已答 {session.answered_count} 题，"
                       f"其中 {session.correct_count} 题正确。")
    if review:
        if "get_chapter_report" in review.facts:
            context.append(load_report_prompts())
        context.append("本轮已查询的工具数据（仅作证据）\n" + json.dumps(review.facts, ensure_ascii=False))
    return [SystemMessage(content="\n".join(context)), *history, HumanMessage(content=query)]


def validation_message(error):
    fields = ", ".join(".".join(map(str, item["loc"])) for item in error.errors())
    message = f"工具参数有误，请检查 {fields} 的名称、类型和范围。"
    if "course_id" in fields:
        message += "课程编号仅支持 C001 和 C002。"
    return message


def course_tool(func):
    """直接 invoke 和 Agent 调用共用相同的输入检查与错误处理。"""
    @wraps(func)
    def monitored(*args, **kwargs):
        logger.info("调用课程工具 %s", func.__name__)
        try:
            result = func(*args, **kwargs)
        except sqlite3.Error as exc:
            logger.error("%s 数据库异常 %s", func.__name__, type(exc).__name__)
            raise ToolException("学习数据库暂时不可用，请检查运行库路径、权限和连接。") from exc
        except ValueError as exc:
            raise ToolException(str(exc)) from exc
        except Exception as exc:
            logger.error("%s 调用失败 %s", func.__name__, type(exc).__name__)
            raise ToolException("课程工具暂时不可用，请稍后重试。") from exc
        logger.info("完成课程工具 %s", func.__name__)
        return result

    wrapped = tool(monitored)
    # LangChain 默认会忽略额外参数。显式拒绝伪造的 student_id、question_id 等。
    wrapped.args_schema.model_config["extra"] = "forbid"
    wrapped.args_schema.model_rebuild(force=True)
    wrapped.handle_validation_error = validation_message
    wrapped.handle_tool_error = True
    return wrapped
