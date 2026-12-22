# CourseTutor-Agent User Guide

CourseTutor-Agent is an intelligent teaching assistant designed for two computer science courses: **Data Structures and Algorithms** and **Computer Operating Systems**. You can use the 30 built-in simulated student accounts to complete exercises, review incorrect answers, and view learning reports. You can also integrate Alibaba Cloud Model Studio to ask the teaching assistant questions and access relevant textbook references.

**Note:** All student information in this project is synthetically generated and contains no real student personal data.

## 1. Set Up the Project and Install Dependencies

**Using Python's built-in venv**

```bash
python3.12 -m venv .venv
source .venv/bin/activate
```

**Using Conda**

```bash
conda create -n course-tutor python=3.12 -y
conda activate course-tutor
```

Install the dependencies in the activated environment. Copy the entire command block and keep the backslashes at the end of each line.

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

If the final command displays `No broken requirements found.`, you are ready to launch the application.

## 2. Code Layout

```graphql
.
├── app.py                                   # Streamlit entry point, student and course selection, and page navigation
├── readme_zh.md                             # Chinese user guide
├── .streamlit/                              # Streamlit configuration
│   └── config.toml                          # Global theme and color settings
├── ui/                                      # Student-facing user interface
│   ├── course_views.py                      # Knowledge Q&A, targeted practice, mistake review, and learning reports
│   └── styles.css                           # Page layouts and component styles
├── agent/                                   # Conversational and teaching logic
│   ├── react_agent.py                       # Manages multi-turn conversations, model and tool calls, and response streaming
│   ├── state.py                             # Maintains session state, current questions, and practice progress
│   ├── teaching.py                          # Selects review material based on student profiles, mistakes, and learning statistics
│   └── tools/                               # Tools available to the teaching assistant
│       ├── agent_tools.py                   # Encapsulates textbook retrieval, question selection, grading, and learning queries
│       └── middleware.py                    # Organizes conversation context, validates tool arguments, and handles exceptions
├── model/                                   # Model integration
│   └── factory.py                           # Initializes chat and embedding models on demand
├── config/                                  # Project configuration
│   ├── agent.yml                            # Runtime database path and default student ID
│   ├── rag.yml                              # Chat and embedding model names
│   ├── chroma.yml                           # Text chunking, vector indexing, and retrieval parameters
│   ├── textbook.yaml                        # Mappings between courses, textbooks, and PDF files
│   ├── textbook_headings.yaml               # Chapter starting pages and heading correction rules
│   └── prompts.yml                          # Paths to prompt files
├── prompts/                                 # LLM prompts
│   ├── course_prompt.txt                    # Teaching assistant role, course scope, and tool usage guidelines
│   ├── report_prompt.txt                    # Instructions for generating learning reports and review recommendations
│   └── rag_summarize.txt                    # Instructions for generating answers from retrieved textbook passages
├── data/                                    # Course data and textbooks
│   ├── README.md                            # Data fields and relationships between tables
│   ├── questions/                           # JSON question banks for both courses
│   │   ├── data_structure_questions.json    # Data Structures question bank
│   │   └── operating-system-questions.json  # Operating Systems question bank
│   ├── external/                            # Six CSV tables used to initialize SQLite
│   │   ├── student.csv                      # Simulated student profiles
│   │   ├── course.csv                       # Course information
│   │   ├── knowledge_point.csv              # Chapter and knowledge point hierarchy
│   │   ├── question_knowledge.csv           # Mappings between questions and knowledge points
│   │   ├── answer_record.csv                # Initial student answer records
│   │   └── study_record.csv                 # Initial knowledge mastery scores and learning progress
│   ├── textbooks/                           # OCR-processed textbook PDFs for both courses
│   └── processed/                           # Textbook preprocessing outputs
│       ├── textbook_chunks.jsonl            # Exported textbook chunks and source metadata
│       └── chunk_quality.json               # Text chunk quality report
├── database/                                # SQLite database and practice-related business logic
│   ├── README.md                            # Database construction, validation, and backup instructions
│   ├── build_db.py                          # Validates and imports JSON and CSV data, then generates the database and sync report
│   ├── practice.py                          # Retrieves profiles, selects and grades questions, saves answers, and computes learning statistics
│   ├── test_database.py                     # Tests database construction, data relationships, and practice functionality
│   └── tutor.sqlite3                        # Sample database copied to the runtime database on first launch by default
├── rag/                                     # Textbook preprocessing, vector indexing, and retrieval
│   ├── build_vector.py                      # Reads PDFs, cleans text, and exports text chunks
│   ├── section_splitter.py                  # Identifies section headings and tracks chapter context across pages
│   ├── chunk_quality.py                     # Checks source text coverage, chunk lengths, and section numbering
│   ├── build_vector_db.py                   # Generates embeddings in batches, writes them to Chroma, and validates the vector database
│   ├── vector_store.py                      # Loads the published vector database and creates a retriever
│   └── rag_service.py                       # Retrieves textbook passages by course and formats text and page references
├── chroma_db                                # Symbolic link to the local Chroma vector database directory
├── utils/                                   # Shared utility functions
│   ├── config_handler.py                    # Loads YAML configuration files
│   ├── file_handler.py                      # Reads PDFs page by page, extracts source metadata, and computes file hashes
│   ├── logger_handler.py                    # Configures console logging and daily log files
│   ├── path_tool.py                         # Locates the project root and resolves file paths
│   ├── prompt_loader.py                     # Loads prompt files
│   └── text_cleaner.py                      # Removes OCR watermarks, headers, footers, and irregular line breaks
├── figures/                                 # Images used in project documentation
└── logs/                                    # Application runtime logs
```

## 3. Usage Examples

### 3.1 Build the Vector Database and Restart the Application

Before building the vector database, confirm that the dry run has generated text chunks for both courses.

```bash
python -m rag.build_vector_db
```

Once you see `已校验并发布` (Validated and published) or `当前教材库已校验` (The current textbook database has been validated), launch the application in the **same terminal**.

```bash
python -m streamlit run app.py
```

If the database construction process is interrupted, rerun the standard build command to resume. Changing the embedding model requires rebuilding the vector database. Use `python -m rag.build_vector_db --rebuild` only when you intend to regenerate all embeddings.

### 3.2 Knowledge Q&A and Targeted Practice

**Try a multi-turn conversation**

Select **Computer Operating Systems → Knowledge Q&A** and send the following three messages in sequence.

> What is an adjacency list?

![1797925860701](figures/1797925860701.png)

> What is an adjacency matrix?

![1797925956210](figures/1797925956210.png)

Once the teaching assistant retrieves relevant textbook content, expand **Textbook Sources (教材来源)** below the response to view the textbook title, PDF page numbers, and original passages.

When you receive a practice question in the chat, you can directly reply with `B`, `我选 B` (I choose B), `对` (True), or `错` (False). Entering an option letter immediately submits your answer for grading. If you would like a hint before answering, reply with `给我一点提示` (Give me a hint).

> Give me three practice questions related to these two concepts.

![1797925989838](figures/1797925989838.png)

You can also click **Ask the Tutor to Explain (请助教讲解)** under **My Mistakes (我的错题)** or **Ask the Tutor to Create a Study Plan (请助教制定复习计划)** under **Learning Report (学习报告)**.

Click **New Conversation (新建会话)** to start a new conversation for the current course.

Conversation history and unfinished practice sessions are stored in memory and may be lost when you refresh the page or restart the service.

### 3.3 Personalized Study Plans

The teaching assistant creates personalized study plans based on students' practice performance and learning goals recorded in the system.

You can ask the teaching assistant directly through the multi-turn chat interface or click **Ask the Tutor to Create a Study Plan (请助教制定复习计划)** under **Learning Report (学习报告)**.

![1797926019295](figures/1797926019295.png)

![1797926046510](figures/1797926046510.png)

![1797926064910](figures/1797926064910.png)

---

**CourseTutor-Agent is a personalized intelligent tutoring system designed for Data Structures and Algorithms and Computer Operating Systems.**

Built with LangChain and LangGraph, the teaching agent supports multi-turn conversations and autonomous tool calling. It integrates Retrieval-Augmented Generation (RAG) with the Chroma vector database to provide course-specific answers with traceable textbook references.

SQLite manages student profiles, question banks, knowledge points, and historical learning records, enabling targeted practice, automatic grading, mistake review, learning analytics, and the identification of weak knowledge areas.

By combining students' learning goals, proficiency levels, and historical performance, the system provides personalized explanations, review recommendations, and targeted exercises through an interactive Streamlit interface.
