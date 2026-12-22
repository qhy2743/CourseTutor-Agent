# CourseTutor-Agent 中文使用指南

CourseTutor-Agent 是一款面向**数据结构与算法**和**计算机操作系统**的课程助教。你可以用内置的 30 个模拟学生账号做题、查看错题和学习报告，也可以接入阿里云百炼，向助教提问并查看教材出处。

**第一次使用，建议先完成第 1～3 步，提交一道题。** 这部分只用本地数据，无需 API Key。想体验教材问答和连续追问，再完成第 4 步。

| 想使用的功能 | 需要准备 |
| --- | --- |
| 专项练习、判题、查看解析、原题重练、学习统计 | Python 环境和项目附带的 SQLite 示例库 |
| 智能对话、错题讲解、个性化复习计划 | 再配置百炼 API Key 和可用的对话模型 |
| 检索教材、查看书名与 PDF 页码 | 再用两本 OCR 教材构建本地 Chroma 向量库。提问时也要调用向量模型 |

## 1. 打开项目并安装依赖

以下命令使用 **Linux、Bash 和 Python 3.12**。Windows 用户可以在 WSL 2 的 Ubuntu 终端中执行。教材建库脚本依赖 `fcntl` 和 GNU `stat`，建议把项目放在 Linux 本地磁盘上。

下载并解压项目，在包含 `app.py`、`agent/`、`config/` 和 `database/` 的目录中打开终端。后续命令都在这个目录执行。若下载的文件夹叫 `CourseTutor-Agent-main`，就进入该文件夹。

先选择一种方式创建隔离环境。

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

## 2. 第一次启动

确认项目里有 [database/tutor.sqlite3](database/tutor.sqlite3)，然后运行以下命令。

```bash
python -m streamlit run app.py
```

保持终端运行，在浏览器中打开终端显示的 **Local URL**，通常为 [http://localhost:8501](http://localhost:8501)。按 `Ctrl+C` 可以停止服务。

首次启动时，应用会把示例库复制到当前用户的 `~/.local/share/course-tutor/tutor.sqlite3`。后续启动会复用这份运行库，新的作答记录也保存在这里。示例账号已经带有模拟练习记录，因此第一次打开学习报告就能看到数据。

> 左侧的学生选择器用于切换模拟账号。使用同一套运行库的人可以选择其中任意账号，适合本地体验和教学演示。

## 3. 先完成一次练习

1. 在左侧选择 **S001 陈思远**，课程选择 **计算机操作系统**。
2. 打开 **专项练习**，章节选择 **第二部分 进程管理**，知识点选择 **死锁原理与处理**，题目数量设为 **3**。
3. 点击 **开始练习**，选择一个答案并点击 **提交答案**。查看参考答案和解析，再点击 **下一题**。
4. 打开 **我的错题**，按知识点筛选历史错误作答。点击 **重新练习** 可以重做原题。后来答对的题目仍保留历史错题记录。
5. 打开 **学习报告**，查看累计作答、已练题目、正确率和章节掌握度。薄弱点默认取作答至少 3 次、正确率低于 60% 的知识点，最多展示 5 项。

每次可选 1～20 道题。遇到题量不足时，页面会显示实际抽到的数量。切换课程后，当前浏览器会话会分别保留两门课的聊天和练习进度。切换学生会清空页面里的会话状态，已提交的成绩保存在 SQLite 中。

## 4. 启用智能问答和教材检索

先在运行 Streamlit 的终端按 `Ctrl+C`，保持 Python 环境已激活。

### 4.1 配置百炼 API Key

在[阿里云百炼控制台](https://bailian.console.aliyun.com/)创建 API Key。请确认密钥所属地域、模型权限与 SDK 接入地域匹配，详见[阿里云百炼 API Key 指南](https://help.aliyun.com/zh/model-studio/get-api-key)。

项目从 [config/rag.yml](config/rag.yml) 读取模型名。当前对话模型配置为 `qwen3.7-max`，向量模型配置为 `text-embedding-v4`。如果账号无法使用配置中的对话模型，请把 `chat_model_name` 改为该地域已开通、支持工具调用的通义千问模型。

在 Bash 中逐行运行。执行第一行后粘贴密钥并按回车，输入时屏幕会隐藏密钥。

```bash
read -r -s -p "请输入百炼 API Key " DASHSCOPE_API_KEY
echo
export DASHSCOPE_API_KEY
```

密钥只在当前终端及其启动的程序中生效。请勿把真实密钥写进代码、配置文件或提交到仓库。模型请求会向百炼发送相应的教材文本、问题或生成回答所需的学习数据，可能产生 API 费用。

### 4.2 准备教材和存储目录

在 [data/textbooks/](data/textbooks/) 确认有两本带可提取文字层的 PDF。

- `《数据结构（C语言版）》严蔚敏 吴伟民_OCR.pdf`
- `《计算机操作系统（第四版）》汤小丹_OCR.pdf`

若下载包缺少教材，请自行准备有权使用的对应版本。文件名和空格要与 [config/textbook.yaml](config/textbook.yaml) 一致。更换教材版本或 PDF 页序时，还需核对 [config/textbook_headings.yaml](config/textbook_headings.yaml) 中的章节起始页。

项目里的 `chroma_db` 可能是指向原开发机器的软链接。请显式指定自己机器上的本地目录，建库和启动应用时使用相同的值。

```bash
export COURSE_TUTOR_CHROMA_DIR="$HOME/.local/share/course-tutor/chroma_db"
python -m rag.build_vector_db --dry-run
```

预演会读取、清洗和分块两本教材，输出各自的页数、文本块数量和目标目录。此过程无需密钥，也不会调用向量模型。建库脚本直接读取 PDF，已有的 `textbook_chunks.jsonl` 只是分块结果的导出文件。

### 4.3 建库并重新启动

确认预演结果中两门课都有文本块，再正式建库。

```bash
python -m rag.build_vector_db
```

看到“已校验并发布”或“当前教材库已校验”后，在**同一个终端**启动应用。

```bash
python -m streamlit run app.py
```

如果建库中断，重新执行普通建库命令即可续建。更换向量模型后需要重新建库。只有确定要重新计算全部向量时才使用 `python -m rag.build_vector_db --rebuild`。

### 4.4 试一次连续问答

选择 **计算机操作系统 → 知识问答**，依次发送下面三条消息。

> 什么是死锁？请结合教材解释四个必要条件。

> 用两个进程互相等待资源的例子解释刚才的条件。

> 给我出三道死锁题。

助教检索到教材后，可以展开回答下方的 **教材来源** 查看书名、PDF 页码和原文片段。在聊天中收到题目后，可直接回复 `B`、`我选 B` 或 `对`、`错`。选项字母会直接提交判分，想先看提示时可以回复“给我一点提示”。

还可以在 **我的错题** 中点击 **请助教讲解**，或在 **学习报告** 中点击 **请助教制定复习计划**。点击 **新建会话** 可以重新开始当前课程的对话。聊天记忆与未完成的题组保存在内存里，刷新页面或重启服务后可能丢失。

## 5. 下次启动

回到项目根目录，重新激活之前创建的 Python 环境。使用 venv 时执行 `source .venv/bin/activate`，使用 Conda 时执行 `conda activate course-tutor`。

只做本地练习时，直接运行 `python -m streamlit run app.py`。要继续使用教材问答，请在新终端重新设置密钥和向量库路径。已建好的教材库可以直接复用。

```bash
read -r -s -p "请输入百炼 API Key " DASHSCOPE_API_KEY
echo
export DASHSCOPE_API_KEY
export COURSE_TUTOR_CHROMA_DIR="$HOME/.local/share/course-tutor/chroma_db"
python -m streamlit run app.py
```

## 常见问题

| 现象 | 处理方法 |
| --- | --- |
| 提示找不到 `app.py` 或 `rag` | 确认终端当前目录同时包含 `app.py` 和 `rag/`，从这里运行 `python -m ...`。 |
| 提示缺少 Python 模块 | 激活安装依赖时使用的环境，运行 `python -m pip check`，再核对第 1 步的安装命令。 |
| 提示“对话模型尚未配置” | 在启动应用的终端设置 `DASHSCOPE_API_KEY`，然后重启 Streamlit。可用 `test -n "$DASHSCOPE_API_KEY" && echo "已设置"` 检查密钥是否已填入。 |
| 能对话，但教材检索不可用 | 核对建库和启动时的 `COURSE_TUTOR_CHROMA_DIR`，确认里面有 `build_manifest.json` 和对应版本目录，并检查向量模型权限。 |
| 建库提示 `fcntl`、`stat` 或 NFS 错误 | 在 Linux 或 WSL 2 中运行，把向量库目录设在本地磁盘。若用户主目录也是 NFS，请另选持久的本地路径。 |
| 提示“无法访问学习数据库” | 检查示例库是否存在、运行库目录是否可写。如果设置过 `COURSE_TUTOR_DB`，它应指向已存在的 SQLite 文件。执行 `unset COURSE_TUTOR_DB` 可恢复默认路径。 |
| 想备份自己的成绩 | 停止使用该运行库的程序后，备份 `~/.local/share/course-tutor/tutor.sqlite3` 或 `COURSE_TUTOR_DB` 指定的文件。 |

### 下载包缺少 SQLite 示例库时

如果 `database/tutor.sqlite3` 缺失，且 [data/questions/](data/questions/) 中的两份题库 JSON 和 [data/external/](data/external/) 中的六张 CSV 齐全，可以从项目根目录执行以下命令生成示例库。

```bash
python database/build_db.py --data-dir data --output database/tutor.sqlite3
```

构建脚本会拒绝覆盖已有数据库或同名同步报告。更新源数据、发布新库及保留已有作答的注意事项见 [SQLite 数据库说明](database/README.md)。项目架构和各阶段实现见 [开发说明](readme.md)。
