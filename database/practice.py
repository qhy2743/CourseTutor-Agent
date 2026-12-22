"""本地练习与可供 Agent 调用的业务函数。仅需 Python 标准库。"""
import argparse,json,sqlite3,uuid,time
from datetime import datetime,timezone,timedelta
from pathlib import Path
from contextlib import closing

DB=Path(__file__).with_name('tutor.sqlite3')

def connect(path=DB):
    # 连接已有运行库，启用外键；调用方负责关闭连接，不存在的库不会创建
    db=sqlite3.connect(Path(path).resolve().as_uri()+'?mode=rw',uri=True)
    db.row_factory=sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    return db


def get_student_profile(db, student_id):
    # 查询学生档案，返回字典
    if not isinstance(student_id, str) or not student_id.strip():
        raise ValueError('student_id 必须是非空字符串')
    student_id = student_id.strip()
    row = db.execute("""SELECT student_id,student_name,education_level,major,
        learning_goal,current_level FROM student WHERE student_id=?""", (student_id,)).fetchone()
    if row is None:
        raise ValueError(f'学生不存在：{student_id}')
    return dict(row)


def list_courses(db):
    #查询课程列表，返回列表[]
    return [dict(row) for row in db.execute("""SELECT course_id,course_name,
        description,total_chapters FROM course ORDER BY course_id""")]


def list_knowledge_points(db, course_id, chapter=None):
    #查询知识结构，返回章节和具体知识点列表
    if not isinstance(course_id, str) or not course_id.strip():
        raise ValueError('course_id 必须是非空字符串')
    course_id = course_id.strip()
    if chapter is not None:
        if not isinstance(chapter, str) or not chapter.strip():
            raise ValueError('chapter 必须是非空字符串，或不传该参数')
        chapter = chapter.strip()
    if db.execute('SELECT 1 FROM course WHERE course_id=?', (course_id,)).fetchone() is None:
        raise ValueError(f'课程不存在：{course_id}')
    sql = """SELECT knowledge_id,course_id,chapter,knowledge_name,parent_id,
        difficulty FROM knowledge_point WHERE course_id=?"""
    params = [course_id]
    if chapter is not None:
        sql += ' AND chapter=?'
        params.append(chapter)
    sql += ' ORDER BY knowledge_id'
    return [dict(row) for row in db.execute(sql, params)]


def draw_questions(db,student_id,course_id,topic,count=3):
    # 按课程及知识点/章节关键词抽取 1～20 题，优先未练或少练题；不返回答案，用于测试学生的时候
    
    if not 1<=count<=20:raise ValueError('每次可抽取 1 到 20 道')
    rows=db.execute("""SELECT p.* FROM practice_pool p
        LEFT JOIN answer_record a ON p.question_id=a.question_id AND a.student_id=?
        WHERE p.course_id=? AND (instr(p.knowledge_name,?)>0 OR instr(p.chapter,?)>0)
        GROUP BY p.question_id ORDER BY count(a.record_id),random() LIMIT ?""",
        (student_id,course_id,topic,topic,count))
    return [{**{k:r[k] for k in r.keys() if k!='options_json'},'options':json.loads(r['options_json'])} for r in rows]

def submit_answer(db,student_id,question_id,answer,seconds=0, *, attempt_id=None):
    # 判断答题对错
    #规范化之后，保存答题记录

    r=db.execute("""SELECT p.question_type,p.options_json,q.answer_json,q.explanation
        FROM practice_pool p JOIN question q USING(question_id) WHERE p.question_id=?""",(question_id,)).fetchone()
    if not r:raise ValueError('此题不在练习池')
    v=answer.strip().upper()
    if r['question_type']=='true_false':
        v={'对':'正确','是':'正确','T':'正确','√':'正确','错':'错误','否':'错误','F':'错误','×':'错误'}.get(v,v)
        valid=['正确','错误']
    else: valid=list(json.loads(r['options_json']))
    if v not in valid:raise ValueError('请输入 '+' / '.join(valid))
    key=json.loads(r['answer_json'])
    now=datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')
    # 工具为每次出题分配固定编号，利用现有主键防止请求重试重复记分。
    record_id = 'P' + (attempt_id or uuid.uuid4().hex)
    with db:
        result = db.execute("""INSERT INTO answer_record
            (record_id,student_id,question_id,user_answer,is_correct,time_spent,answer_time)
            VALUES(?,?,?,?,?,?,?) ON CONFLICT(record_id) DO NOTHING""",
            (record_id,student_id,question_id,v,int(v==key),max(0,int(seconds)),now))
        if result.rowcount != 1:
            raise ValueError('本次作答已提交，请勿重复提交')
    return dict(is_correct=v==key,answer=key,explanation=r['explanation'])

def knowledge_report(db, student_id, course_id, chapter=None):
    """统计练习池中实际作答过的知识点。掌握度与章节报告采用相同的平滑公式。"""
    rows = db.execute("""
        SELECT p.course_id, p.chapter, p.knowledge_id, p.knowledge_name,
               COUNT(*) AS attempts, SUM(a.is_correct) AS correct,
               COUNT(DISTINCT p.question_id) AS distinct_questions,
               ROUND(AVG(a.is_correct), 4) AS accuracy,
               ROUND((SUM(a.is_correct)+1.0)/(COUNT(*)+2), 4) AS mastery_score,
               MAX(a.answer_time) AS last_study_time
        FROM answer_record a JOIN practice_pool p USING(question_id)
        WHERE a.student_id=? AND p.course_id=? AND (? IS NULL OR p.chapter=?)
        GROUP BY p.course_id, p.chapter, p.knowledge_id, p.knowledge_name
        ORDER BY AVG(a.is_correct), attempts DESC, p.knowledge_id
    """, (student_id, course_id, chapter, chapter))
    return [dict(row) for row in rows]


def weak_knowledge_points(db, student_id, course_id, min_attempts=3, threshold=0.6, limit=5):
    """按未舍入的正确率筛选，优先返回正确率低且作答次数多的知识点。"""
    if min_attempts < 1 or not 0 <= threshold <= 1 or not 1 <= limit <= 20:
        raise ValueError('请检查最少作答次数、正确率阈值和返回数量')
    points = knowledge_report(db, student_id, course_id)
    return [p for p in points if p['attempts'] >= min_attempts
            and p['correct'] / p['attempts'] < threshold][:limit]


def chapter_report(db,student_id,course_id):
    # 按章节返回作答次数、答对次数、不同题目数、正确率、平滑掌握度

    return [dict(r) for r in db.execute("""SELECT chapter,SUM(attempts) attempts,SUM(correct) correct,
        SUM(distinct_questions) distinct_questions,round(1.0*SUM(correct)/SUM(attempts),4) accuracy,
        round((SUM(correct)+1.0)/(SUM(attempts)+2),4) mastery_score
        FROM practice_stats WHERE student_id=? AND course_id=? GROUP BY chapter
        ORDER BY accuracy,attempts DESC,chapter""",(student_id,course_id))]

def recent_mistakes(db, student_id, course_id, limit=5, *, with_feedback=False):
    """按作答时间倒序查询历史错题。讲解时可附带题库中的选项、答案和解析。"""
    rows = db.execute("""
        SELECT p.question_id, p.knowledge_name, p.question, a.user_answer, a.answer_time,
               p.options_json, q.answer_json, q.explanation
        FROM answer_record a JOIN practice_pool p USING(question_id) JOIN question q USING(question_id)
        WHERE a.student_id=? AND p.course_id=? AND a.is_correct=0
        ORDER BY a.answer_time DESC, a.rowid DESC LIMIT ?
    """, (student_id, course_id, max(1, min(20, limit))))
    results = []
    for row in rows:
        item = {key: row[key] for key in ("question_id", "knowledge_name", "question", "user_answer", "answer_time")}
        if with_feedback:
            item.update(options=json.loads(row["options_json"]), answer=json.loads(row["answer_json"]),
                        explanation=row["explanation"])
        results.append(item)
    return results

def main():
  
    parser=argparse.ArgumentParser(description='本地课程练习。默认使用独立的 DEMO 账号。')
    parser.add_argument('--course',choices=['C001','C002'],default='C002')
    parser.add_argument('--topic',default=None)
    parser.add_argument('--count',type=int,default=3,choices=range(1,21))
    action=parser.add_mutually_exclusive_group()
    action.add_argument('--report',metavar='ID',help='仅查看指定学生的章节报告')
    action.add_argument('--student-profile',metavar='ID',help='只读查询学生档案，输出 JSON')
    action.add_argument('--list-courses',action='store_true',help='只读查询课程列表，输出 JSON')
    action.add_argument('--knowledge-points',action='store_true',help='只读查询指定课程的知识结构，输出 JSON')
    parser.add_argument('--chapter',help='配合 --knowledge-points 使用，按完整章节名精确筛选')
    parser.add_argument('--db',default=DB)
    args=parser.parse_args()
    if args.chapter is not None and not args.knowledge_points:
        parser.error('--chapter 只能与 --knowledge-points 一起使用')
    student=args.report or 'DEMO'
    with closing(connect(args.db)) as db:
        try:
            if args.student_profile is not None:
                result=get_student_profile(db,args.student_profile)
            elif args.list_courses:
                result=list_courses(db)
            elif args.knowledge_points:
                result=list_knowledge_points(db,args.course,args.chapter)
            else:
                result=None
        except ValueError as error:
            parser.error(str(error))
        if result is not None:
            print(json.dumps(result,ensure_ascii=False,indent=2))
            return
        if not args.report:
            topic=args.topic if args.topic is not None else ('死锁' if args.course=='C002' else '栈')
            questions=draw_questions(db,student,args.course,topic,args.count)
            if not questions: print('没有匹配题目，请换用章节或知识点中的关键词。');return
            with db:
                db.execute("""INSERT INTO student
                    (student_id,student_name,education_level,major,learning_goal,current_level)
                    VALUES (?,?,?,?,?,?) ON CONFLICT(student_id) DO NOTHING""",
                    ('DEMO','测试用户','本科','计算机科学与技术','功能测试','初级'))
            score=0
            for i,q in enumerate(questions,1):
                print(f"\n{i}/{len(questions)}  {q['question_id']}  {q['question']}")
                for label,option in q['options'].items():print(f'{label}. {option}')
                start=time.monotonic()
                while True:
                    try:
                        ans=input('请输入选项字母或对/错，输入 Q 退出 > ')
                        if ans.strip().upper()=='Q':return
                        result=submit_answer(db,student,q['question_id'],ans,time.monotonic()-start)
                        break
                    except ValueError as error:print(error)
                    except (EOFError,KeyboardInterrupt):return
                score+=int(result['is_correct'])
                print('答对了' if result['is_correct'] else '答错了', '  参考答案',result['answer'])
                print(result['explanation'])
            print(f"\n本轮答对 {score}/{len(questions)}")
        print(f'\n{student} 本课程累计结果（仅练习池内题目）')
        rows=chapter_report(db,student,args.course)
        if not rows:print('此账号在该课程暂无可统计的答题记录。')
        for r in rows:
            print(f"{r['chapter']}  答对 {r['correct']}/{r['attempts']}  涉及 {r['distinct_questions']} 道不同题目  正确率 {r['accuracy']:.1%}  平滑掌握度 {r['mastery_score']:.4f}")
        for r in recent_mistakes(db,student,args.course,3):
            print('近期错题',r['question_id'],r['knowledge_name'],'作答',r['user_answer'])
if __name__=='__main__':main()
