# 课程数据库：构建、验证与恢复

当前数据源为本项目的 JSON、CSV，教材 PDF 由 RAG 单独处理。

database 文件夹专门负责结构化数据库的构建和访问。

| 文件             | 作用                                                 | 执行时机 |
| ---------------- | ---------------------------------------------------- | -------- |
| build_db.py      | 校验当前源文件，构建新库和同步报告；拒绝覆盖已有输出 | 数据库初始化或同步时 |
| tutor.sqlite3    | 已验证并发布的当前数据库                             | 项目运行期间，由业务函数访问 |
| practice.py      | 抽题、判题并记录、近期错题、章节统计及命令行练习     | 命令行练习时；后续由 Agent 工具调用 |
| test_database.py | 在本地临时副本运行导入和业务回归验证                 | 修改代码或数据后的验证阶段 |
| backups/         | 同步前的完整旧库及备份核验信息                       | 数据库同步前备份，或需要恢复旧版本时 |

## 各个文件的职责与调用关系

### 1. build_db.py：构建结构化数据库

读取原始 JSON 和 CSV 文件，创建 SQL 数据表，建立不同数据表之间的关联关系，然后将数据写入新数据库。

当前脚本直接读取本项目的 `data/questions/` 和 `data/external/`，校验后输出指定名称的新库；正式替换前需要验证并备份旧库。

### 2. tutor.sqlite3：实际的数据库

存储导入后的题库、学生信息及学习记录。业务函数通过 SQL 查询这些数据，学生提交答案后也由业务函数将作答写入所指定的运行数据库。

### 3. practice.py：Agent 工具与数据库之间的业务逻辑层

`practice.py` 负责业务逻辑：学生档案查询、课程与知识结构查询、抽题、判题、错题查询和学习统计。后续 Agent 工具调用这些业务函数，由业务函数执行 SQL 并返回结果。

例如，用户提出问题：“帮我查询操作系统中关于‘死锁’的三道题。”

接入课程 Agent 工具后的执行流程如下。当前抽题等业务函数已经存在，课程业务工具尚待封装并注册到 Agent。

```mermaid
sequenceDiagram
    participant U as 用户
    participant A as ReAct Agent
    participant T as Agent Tool
    participant B as practice.py
    participant D as SQLite

    U->>A: 给我出三道死锁题
    A->>T: 调用抽题工具
    T->>B: 执行 draw_questions
    B->>D: 执行 SQL 查询
    D-->>B: 返回三道题目
    B-->>T: 返回题干和选项
    T-->>A: 工具执行结果
    A-->>U: 展示习题
```

后续在 `agent/tools/agent_tools.py` 中使用 `@tool` 装饰器，将这些业务函数封装成 Agent 可以调用的工具，再在 `agent/react_agent.py` 中注册。

## practice.py 的函数说明

业务函数的第一个参数 `db` 是已经打开的数据库连接。除提交答案会写入作答记录外，查询函数均返回普通 Python 字典或字典列表，方便前端展示及后续 Agent 工具封装。

| 函数 | 参数与返回结果 | 是否写入数据 |
| --- | --- | --- |
| `connect(path=DB)` | 打开指定的已有数据库，返回连接对象；默认路径是同目录的 `tutor.sqlite3` | 连接本身不写业务记录 |
| `get_student_profile(db, student_id)` | 按学号返回学生六项档案的字典 | 否 |
| `list_courses(db)` | 返回全部课程的字典列表，按课程编号排序 | 否 |
| `list_knowledge_points(db, course_id, chapter=None)` | 返回指定课程的章节和知识点列表，可按完整章节名精确筛选 | 否 |
| `draw_questions(db, student_id, course_id, topic, count=3)` | 按课程、章节或知识点关键词抽题，返回题干、选项和标签 | 否 |
| `submit_answer(db, student_id, question_id, answer, seconds=0)` | 保存有效作答，返回是否正确、标准答案和解析 | 是 |
| `chapter_report(db, student_id, course_id)` | 返回已作答章节的练习统计 | 否 |
| `recent_mistakes(db, student_id, course_id, limit=5)` | 返回最近错误作答记录，含重复尝试 | 否 |
| `main()` | 解析命令行参数，执行查询、报告或 DEMO 交互练习 | 取决于所选操作 |

### connect：准备数据库连接

`connect()` 不会新建缺失的数据库文件，文件不存在时连接失败。它设置 `sqlite3.Row`，让查询结果可以按字段名称读取，并开启外键检查。调用方用 `with closing(connect(path)) as db:` 管理连接，结束后自动关闭。运行库位置仍需遵守下面的 NFS 存储说明。

### get_student_profile：查询学生档案

例如 `get_student_profile(db, "S001")`，返回 `student_id`、`student_name`、`education_level`、`major`、`learning_goal`、`current_level`。学号前后空白会去除；空学号、非字符串和不存在的学生会抛出 `ValueError`，不会选择其他学生代替。这是基本资料查询，不包含最新正确率或掌握度，也不负责登录认证和访问授权。

### list_courses：查询课程列表

`list_courses(db)` 返回每门课程的 `course_id`、`course_name`、`description`、`total_chapters`。当前为 `C001` 数据结构与算法、`C002` 计算机操作系统。课程名和章节数来自数据库；数据库没有课程时返回空列表。

### list_knowledge_points：查询知识结构

`list_knowledge_points(db, "C002")` 返回该课程的全部章节节点和具体知识点。每条包含 `knowledge_id`、`course_id`、`chapter`、`knowledge_name`、`parent_id`、`difficulty`。当前结构中 `parent_id` 为 `None`（命令行 JSON 中为 `null`）的是章节，其余节点指向所属父节点。

`list_knowledge_points(db, "C002", "第二部分 进程管理")` 只返回该章节及其知识点。章节按完整名称精确匹配，不是模糊搜索。课程不存在或参数不合法时抛出 `ValueError`；课程存在但章节未匹配时返回 `[]`。此函数只查知识结构，不计算学生掌握程度。

### draw_questions：按条件抽题

`draw_questions(db, "S001", "C002", "死锁", 3)` 从 `practice_pool` 筛选课程，再在知识点名称和章节名称中匹配关键词。优先选择该学生未练或练习次数少的题，同次数时随机排序；最多返回指定数量，题不够时返回实际数量。数量范围为 1～20。返回题号、课程、知识点、题型、难度、题干、选项，不包含标准答案。当前没有难度或知识点编号筛选参数。

### submit_answer：判题并记录

`submit_answer(db, "S001", "OS085", "D", 35)` 先检查题目是否在练习池，再规范化答案。单选支持小写字母，判断支持“对/错”、`T/F`、`√/×` 等别名。答案合法后与标准答案比较，生成 `P` 开头的唯一记录编号及北京时间，将结果写入 `answer_record`，最后返回 `is_correct`、`answer`、`explanation`。

该函数使用事务提交；学生不存在会被外键约束拦截，答案格式不合法会报错且不写入。耗时保存为非负整数秒。当前支持单选、判断，不更新 `study_record_snapshot`；动态统计通过视图读取新增作答。

### chapter_report：查询章节练习统计

`chapter_report(db, "S001", "C002")` 通过 `practice_stats` 汇总当前练习池内的全部历史作答，返回 `chapter`、`attempts`、`correct`、`distinct_questions`、`accuracy`、`mastery_score`。重复做同一道题会增加作答次数，但不同题目数只计一次。

正确率为答对次数除以作答次数；平滑掌握度为 `(答对次数+1)/(作答次数+2)`。结果优先显示正确率较低的章节。未作答章节不出现在结果中，不能解释为零分。它不读取导入快照，也不统计练习池以外题型的作答。

### recent_mistakes：查询历史错误作答

`recent_mistakes(db, "S001", "C002", 5)` 返回最近错误作答的题号、知识点名称、题干、学生答案和时间。限制条数会约束在 1～20，按时间倒序排列。同题多次答错会有多条记录；后来答对不会删除过去的错误记录。因此它表示历史错题记录，尚不是“最近一次仍答错”的待复习题列表。

### main：命令行入口

`main()` 根据参数选择三种基础查询、学生章节报告或交互练习。查询操作直接返回，不创建 DEMO 用户或写入作答。没有指定查询/报告操作时，使用 DEMO 账号练习：抽题、展示题目、等待输入、调用判题函数，再输出本轮成绩和累计统计。可输入 `Q` 退出。

## 基础查询的命令行用法

下面的 `/path/on/local/disk/tutor.sqlite3` 需要替换为实际本地运行库路径。三个命令均输出 JSON，只查询，不创建学生或答题记录。

```bash
# 学生档案
python3 database/practice.py --db /path/on/local/disk/tutor.sqlite3 \
  --student-profile S001

# 课程列表
python3 database/practice.py --db /path/on/local/disk/tutor.sqlite3 \
  --list-courses

# 操作系统某一章节的知识结构；不传 --chapter 时返回整门课
python3 database/practice.py --db /path/on/local/disk/tutor.sqlite3 \
  --knowledge-points --course C002 --chapter "第二部分 进程管理"
```

三个基础查询与 `--report` 互斥，不能同时指定；`--chapter` 只能配合 `--knowledge-points` 使用。库中目前的知识点结构仍来自已覆盖题库，不表示两本教材的完整教学大纲。

## 当前同步结果

| 表                    |                               记录数 |
| --------------------- | -----------------------------------: |
| student               |                                   30 |
| course                |                                    2 |
| knowledge_point       | 59（13 个章节节点、46 个具体知识点） |
| question              |                                  593 |
| question_knowledge    |                                  593 |
| answer_record         |                                4,856 |
| study_record_snapshot |                                1,380 |
| practice_pool（视图） |                                  424 |

学生表包含学号、姓名、教育层次、专业、学习目标、基础水平六个字段。题目保留标准化知识点映射和 knowledge_point_detail 原始细粒度标签。

当前 CSV、JSON 是本次同步的权威来源。旧库中的 486 个知识节点、4,987 条旧版模拟作答、14,190 条旧学习快照均完整保存在 backups 中，没有混入当前已修订的数据。本次未发现 P 前缀的应用新增作答记录。今后如果已有真实使用记录，先正常备份数据库并迁移真实记录，不能直接用 CSV 重建覆盖。

## 构建新库：当我们修改了题库或者csv文件的时候，需要运行下面这个更新数据库

在项目根目录执行（Python 3.8+，仅标准库，无须 API Key）：

```bash
python3 -B database/build_db.py \
  --data-dir data \
  --output database/tutor.next.sqlite3
```

从 data/questions 的两个题库 JSON 和 data/external 的六张 CSV 读取数据，另读取可选的 data/questions/review_decisions.json。

## 验证：执行下面这个test的py代码实现自动16项测试

```bash
python3 -B -m unittest discover -s database -p 'test_database.py' -v
```

16 项回归检查覆盖学生档案和映射、复杂答案往返、当前模拟快照与全量历史的一致性、重复/孤立/跨课程关联、父节点环、错误答案格式和时间戳、拒绝覆盖、事务回滚、判分冲突保留、复核批准失效、抽题/正确与错误作答/错题/统计、DEMO 创建及命令行报告，以及新增基础查询的字段、课程隔离、章节筛选、错误参数和只读行为。写入均在本地临时库，不污染正式数据。此前同步报告记录的 12 项测试对应当时的历史状态，本节命令运行当前 16 项测试。测试不依赖项目中必须存在可选复核文件，复核结论失效测试会在临时目录自建夹具。

**查看某个学生的学习统计：从指定数据库中，查询学生 `S001` 在操作系统课程 `C002` 的学习情况**

```bash
python3 database/practice.py --db /path/on/local/disk/tutor.sqlite3 \
  --report S001 --course C002
```

**“从操作系统课程中，抽取最多 3 道与死锁有关的题目。”**

```bash
python3 database/practice.py --db /path/on/local/disk/tutor.sqlite3 \
  --course C002 --topic 死锁 --count 3
```

## 当前 NFS 存储限制

当前项目位于“opt/data”文件夹，会有这种情况
