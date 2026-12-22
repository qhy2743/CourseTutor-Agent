# CourseTutor-Agent 中文使用指南

CourseTutor-Agent 是一款面向**数据结构与算法**和**计算机操作系统**的课程助教。你可以用内置的 30 个模拟学生账号做题、查看错题和学习报告，也可以接入阿里云百炼，向助教提问并查看教材出处。

注：本项目中的学生信息是虚拟构建的，不存在信息泄露问题。

## 1. 打开项目并安装依赖

**使用 Python 自带的 venv**

```bash
python3.12 -m venv .venv
source .venv/bin/activate
```

**使用 Conda**

```bash
conda create -n course-tutor python=3.12 -y
conda activate course-tutor
```

在已激活的环境里安装依赖。请整段复制，保留行尾的反斜杠。

```bash
python -m pip install --upgrade pip
python -m pip install \
  "streamlit==1.40.1" "numpy==1.26.4" "pyarrow==17.0.0" \
  "langchain==0.3.7" "langchain-core==0.3.18" \
  "langchain-community==0.3.7" "langchain-text-splitters==0.3.2" \
  "langgraph==0.2.50" "langgraph-checkpoint==2.1.2" \
  "langchain-chroma==0.1.4" "chromadb==0.5.15" "posthog>=2.4,<6" \
  "dashscope==1.20.14" "pypdf==5.1.0" "PyYAML==6.0.2" \
  "pydantic>=2.7.4,<3" "requests>=2.31,<3"
python -m pip check
```

如果最后一行显示 `No broken requirements found.`，可以启动应用。

## 2. 项目文件指南

```graphql
.
├── app.py                                   # Streamlit 入口，选择学生、课程和功能页面
├── readme_zh.md                             # 中文使用指南
├── .streamlit/                              # Streamlit 配置
│   └── config.toml                          # 全局主题与配色
├── ui/                                      # 学生端界面
│   ├── course_views.py                      # 知识问答、专项练习、我的错题和学习报告
│   └── styles.css                           # 页面布局与组件样式
├── agent/                                   # 助教的对话与教学逻辑
│   ├── react_agent.py                       # 管理多轮对话，调用模型和工具，流式返回回复
│   ├── state.py                             # 保存会话状态、当前题目和练习进度
│   ├── teaching.py                          # 根据档案、错题和学习统计选择复习内容
│   └── tools/                               # 助教可调用的工具
│       ├── agent_tools.py                   # 封装教材检索、抽题、判题和学习查询
│       └── middleware.py                    # 整理对话上下文，校验工具参数并处理异常
├── model/                                   # 模型接入
│   └── factory.py                           # 按需创建对话模型和向量模型
├── config/                                  # 项目运行配置
│   ├── agent.yml                            # 运行库路径与默认学生编号
│   ├── rag.yml                              # 对话模型与向量模型名称
│   ├── chroma.yml                           # 分块、向量建库和检索参数
│   ├── textbook.yaml                        # 课程、教材与 PDF 文件的对应关系
│   ├── textbook_headings.yaml               # 教材章节起始页与标题校正规则
│   └── prompts.yml                          # 各类提示词的文件路径
├── prompts/                                 # 模型提示词
│   ├── course_prompt.txt                    # 助教角色、辅导范围和工具使用规则
│   ├── report_prompt.txt                    # 学习报告与复习建议的生成要求
│   └── rag_summarize.txt                    # 根据教材片段生成回答的要求
├── data/                                    # 课程数据与教材
│   ├── README.md                            # 数据字段与表间关系说明
│   ├── questions/                           # 两门课程的 JSON 题库
│   │   ├── data_structure_questions.json    # 数据结构题库
│   │   └── operating-system-questions.json  # 操作系统题库
│   ├── external/                            # 用于初始化 SQLite 的六张 CSV 表
│   │   ├── student.csv                      # 模拟学生档案
│   │   ├── course.csv                       # 课程信息
│   │   ├── knowledge_point.csv              # 章节与知识点层级
│   │   ├── question_knowledge.csv           # 题目与知识点的对应关系
│   │   ├── answer_record.csv                # 初始作答记录
│   │   └── study_record.csv                 # 初始知识点掌握度与学习进度
│   ├── textbooks/                           # 两门课程经过 OCR 处理的教材 PDF
│   └── processed/                           # 教材预处理结果
│       ├── textbook_chunks.jsonl            # 导出的教材文本块与来源信息
│       └── chunk_quality.json               # 分块质量报告
├── database/                                # SQLite 数据库与练习业务逻辑
│   ├── README.md                            # 数据库构建、校验和备份说明
│   ├── build_db.py                          # 校验并导入 JSON 和 CSV，生成数据库与同步报告
│   ├── practice.py                          # 查询档案、抽题判题、保存作答和统计学习表现
│   ├── test_database.py                     # 验证建库、数据关联和练习功能
│   └── tutor.sqlite3                        # 示例库，默认首次启动时复制为运行库
├── rag/                                     # 教材预处理、向量建库与检索
│   ├── build_vector.py                      # 读取 PDF，清洗文本并导出分块
│   ├── section_splitter.py                  # 识别章节标题，跟踪跨页正文所属章节
│   ├── chunk_quality.py                     # 检查原文覆盖情况、分块长度与章节编号
│   ├── build_vector_db.py                   # 分批生成向量，写入并校验 Chroma 向量库
│   ├── vector_store.py                      # 加载已发布的向量库并创建检索器
│   └── rag_service.py                       # 按课程检索教材，整理原文和页码
├── chroma_db                                # 指向本机 Chroma 向量库目录的符号链接
├── utils/                                   # 公共工具函数
│   ├── config_handler.py                    # 读取 YAML 配置
│   ├── file_handler.py                      # 逐页读取 PDF，提取来源信息并计算文件摘要
│   ├── logger_handler.py                    # 配置终端日志和按日期保存的日志文件
│   ├── path_tool.py                         # 定位项目根目录并解析文件路径
│   ├── prompt_loader.py                     # 加载提示词文件
│   └── text_cleaner.py                      # 清理 OCR 水印、页眉页脚和异常换行
├── image/readme/                            # 项目说明文档配图
└── logs/                                    # 应用运行日志
```

## 3. 运行示例

### 3.1 建库并重新启动

确认预演结果中两门课都有文本块，再正式建库。

```bash
python -m rag.build_vector_db
```

看到“已校验并发布”或“当前教材库已校验”后，在**同一个终端**启动应用。

```bash
python -m streamlit run app.py
```

如果建库中断，重新执行普通建库命令即可续建。更换向量模型后需要重新建库。只有确定要重新计算全部向量时才使用 `python -m rag.build_vector_db --rebuild`。

### 3.2 知识问答与专项练习功能展示

试一次连续问答

选择 **计算机操作系统 → 知识问答**，依次发送下面三条消息。

> 什么是邻接表？

![1797923934761](image/readme_zh/1797923934761.png)![1797924057775](image/readme_zh/1797924057775.png)

> 什么是邻接矩阵？

助教检索到教材后，可以展开回答下方的 **教材来源** 查看书名、PDF 页码和原文片段。在聊天中收到题目后，可直接回复 `B`、`我选 B` 或 `对`、`错`。选项字母会直接提交判分，想先看提示时可以回复“给我一点提示”。

> 给我出三道这两者相关的题目。

![1797924337343](image/readme_zh/1797924337343.png)

还可以在 **我的错题** 中点击 **请助教讲解**，或在 **学习报告** 中点击 **请助教制定复习计划**。点击 **新建会话** 可以重新开始当前课程的对话。聊天记忆与未完成的题组保存在内存里，刷新页面或重启服务后可能丢失。

### 3.3 个性化教学计划

根据学生在线答题情况以及系统记录的学生学习目标，综合制定。

可以选择直接在多轮对话框中询问助教agent或者在 学习报告 中点击 请助教制定复习计划。

![1797925025348](image/readme_zh/1797925025348.png)

![1797925056469](image/readme_zh/1797925056469.png)

![1797925082966](image/readme_zh/1797925082966.png)

综合来说，**CourseTutor-Agent 是一个面向数据结构与算法、计算机操作系统两门课程的个性化智能助教系统。** 项目基于 LangChain 和 LangGraph 构建具备多轮对话与自主工具调用能力的教学 Agent，结合 RAG 检索增强生成技术和 Chroma 向量数据库，实现具有教材来源追溯能力的课程知识问答。通过 SQLite 管理学生档案、习题、知识点及历史学习记录，实现专项练习、自动判题、错题管理、学习统计和薄弱知识点识别。系统能够结合学生学习目标、基础水平及历史作答表现，提供个性化知识讲解、复习建议和针对性练习，并通过 Streamlit 提供可视化交互界面。
