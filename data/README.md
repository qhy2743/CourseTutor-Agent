外部数据介绍：

| 数据类型 | 原始文件 | 后续存储方式 |
|---|---|---|
| 非结构化数据 | 两本计算机课程教材 PDF | Chroma 向量数据库 |
| 结构化数据 | 两个题库 JSON、六个 CSV 文件 | SQLite 关系型数据库 |




1.student.csv：学生信息表
            字段
                student_id：学号
                student_name：姓名
                education_level：本科/研究生/……
                major：专业
                learning_goal：学者这个课是为了什么
                current_level

2.course.csv：课程信息表
        字段
            course_id
            course_name
            description：计算机专业基础课程
            total_chapters：一共有多少章

3.knowledge_point.csv：知识点信息表
            字段
                knowledge_id
                course_id
                chapter
                knowledge_name
                parent_id：所属父节点的编号（层级关系，不代表先修关系）
                difficulty

4.answer_record.csv：答题记录表
            字段
                record_id
                student_id
                question_id
                user_answer
                is_correct
                time_spent
                answer_time

5.study_record.csv：学习进度表，记录学生对于每个知识点的掌握情况
            字段
                student_id
                course_id
                knowledge_id
                mastery_score：平滑后的知识点掌握程度=（正确题数+1）/（总题数+2）                
                study_status：学习状态，是学完了还是正在学？
                last_study_time


6.question_knowledge.csv：题目与知识点映射（知识层级见 knowledge_point.csv）
字段：question_id,course_id,knowledge_id
