"""Validate current JSON/CSV files and build a new SQLite database (stdlib only)."""
import argparse
import csv
import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSV_FIELDS = {
    'student': 'student_id student_name education_level major learning_goal current_level'.split(),
    'course': 'course_id course_name description total_chapters'.split(),
    'knowledge_point': 'knowledge_id course_id chapter knowledge_name parent_id difficulty'.split(),
    'question_knowledge': 'question_id course_id knowledge_id'.split(),
    'answer_record': 'record_id student_id question_id user_answer is_correct time_spent answer_time'.split(),
    'study_record': 'student_id course_id knowledge_id mastery_score study_status last_study_time'.split(),
}
QUESTION_FIELDS = ('question_id course_id question_type difficulty question options_json '
                   'answer_json explanation source knowledge_point_detail review_reason duplicate_of').split()
QUESTION_FILES = ('data_structure_questions.json', 'operating-system-questions.json')
DIFFICULTIES = {'easy', 'medium', 'hard'}
TYPES = {'single_choice', 'multiple_choice', 'true_false', 'composite_choice', 'fill_blank', 'short_answer'}

SCHEMA = """
PRAGMA foreign_keys=ON;
PRAGMA user_version=2;
CREATE TABLE student (
 student_id TEXT PRIMARY KEY NOT NULL, student_name TEXT NOT NULL,
 education_level TEXT NOT NULL, major TEXT NOT NULL,
 learning_goal TEXT NOT NULL, current_level TEXT NOT NULL);
CREATE TABLE course (
 course_id TEXT PRIMARY KEY NOT NULL, course_name TEXT NOT NULL,
 description TEXT, total_chapters INTEGER NOT NULL CHECK(total_chapters>=0));
CREATE TABLE knowledge_point (
 knowledge_id TEXT PRIMARY KEY NOT NULL, course_id TEXT NOT NULL REFERENCES course,
 chapter TEXT NOT NULL, knowledge_name TEXT NOT NULL, parent_id TEXT,
 difficulty TEXT CHECK(difficulty IN ('easy','medium','hard')),
 UNIQUE(knowledge_id,course_id),
 FOREIGN KEY(parent_id,course_id) REFERENCES knowledge_point(knowledge_id,course_id));
CREATE TABLE question (
 question_id TEXT PRIMARY KEY NOT NULL, course_id TEXT NOT NULL REFERENCES course,
 question_type TEXT NOT NULL, difficulty TEXT NOT NULL, question TEXT NOT NULL,
 options_json TEXT NOT NULL, answer_json TEXT NOT NULL, explanation TEXT NOT NULL,
 source TEXT NOT NULL, knowledge_point_detail TEXT, review_reason TEXT,
 duplicate_of TEXT REFERENCES question, UNIQUE(question_id,course_id));
CREATE TABLE question_knowledge (
 question_id TEXT PRIMARY KEY NOT NULL, course_id TEXT NOT NULL, knowledge_id TEXT NOT NULL,
 FOREIGN KEY(question_id,course_id) REFERENCES question(question_id,course_id),
 FOREIGN KEY(knowledge_id,course_id) REFERENCES knowledge_point(knowledge_id,course_id));
CREATE TABLE answer_record (
 record_id TEXT PRIMARY KEY NOT NULL, student_id TEXT NOT NULL REFERENCES student,
 question_id TEXT NOT NULL REFERENCES question, user_answer TEXT NOT NULL,
 is_correct INTEGER NOT NULL CHECK(is_correct IN (0,1)),
 time_spent INTEGER NOT NULL CHECK(time_spent>=0), answer_time TEXT NOT NULL);
CREATE INDEX by_user ON answer_record(student_id,question_id,answer_time);
CREATE TABLE study_record_snapshot (
 student_id TEXT NOT NULL REFERENCES student, course_id TEXT NOT NULL,
 knowledge_id TEXT NOT NULL, mastery_score REAL NOT NULL CHECK(mastery_score BETWEEN 0 AND 1),
 study_status TEXT NOT NULL CHECK(study_status IN ('not_started','learning','mastered')),
 last_study_time TEXT, PRIMARY KEY(student_id,knowledge_id),
 FOREIGN KEY(knowledge_id,course_id) REFERENCES knowledge_point(knowledge_id,course_id));
CREATE VIEW practice_pool AS
 SELECT q.question_id,q.course_id,m.knowledge_id,k.chapter,k.knowledge_name,
 q.question_type,q.difficulty,q.question,q.options_json
 FROM question q JOIN question_knowledge m USING(question_id)
 JOIN knowledge_point k USING(knowledge_id)
 WHERE q.question_type IN ('single_choice','true_false')
 AND q.review_reason IS NULL AND q.duplicate_of IS NULL;
CREATE VIEW practice_stats AS
 SELECT a.student_id,p.course_id,p.chapter,p.knowledge_id,p.knowledge_name,COUNT(*) attempts,
 COUNT(DISTINCT a.question_id) distinct_questions,SUM(a.is_correct) correct,
 ROUND(AVG(a.is_correct),4) accuracy,
 ROUND((SUM(a.is_correct)+1.0)/(COUNT(*)+2),4) mastery_score,MAX(a.answer_time) last_time
 FROM answer_record a JOIN practice_pool p USING(question_id)
 GROUP BY a.student_id,p.course_id,p.chapter,p.knowledge_id,p.knowledge_name;
"""


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def fingerprint(question):
    return hashlib.sha256(dump(question).encode('utf-8')).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique_index(rows, fields, label):
    indexed = {}
    for number, row in enumerate(rows, 1):
        require(all(field in row for field in fields), f'{label} row {number}: missing ID fields')
        key = tuple(row[field] for field in fields)
        require(all(isinstance(v, str) and v.strip() and v == v.strip() for v in key),
                f'{label} row {number}: empty or padded ID')
        require(key not in indexed, f'{label}: duplicate primary key {key}')
        indexed[key] = row
    return {key[0]: value for key, value in indexed.items()} if len(fields) == 1 else indexed


def read_csv(data_dir, name):
    path = data_dir / 'external' / (name + '.csv')
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        fields = reader.fieldnames or []
        require(len(fields) == len(set(fields)) and set(fields) == set(CSV_FIELDS[name]),
                f'{path.name}: unexpected/missing/duplicate CSV columns')
        rows = list(reader)
    require(all(None not in row and all(v is not None for v in row.values()) for row in rows),
            f'{path.name}: malformed CSV row')
    return rows


def parse_time(value, label, nullable=False):
    if not value and nullable:
        return None
    try:
        moment = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except (ValueError, TypeError):
        raise ValueError(f'{label}: invalid ISO timestamp {value!r}') from None
    require(moment.tzinfo is not None and moment.utcoffset() is not None,
            f'{label}: timezone offset is required')
    return moment


def validate_question(q):
    needed = {'question_id', 'course', 'chapter', 'knowledge_point', 'difficulty',
              'question_type', 'question', 'answer', 'explanation', 'source'}
    require(needed <= q.keys(), f'question missing fields: {q.get("question_id")}')
    qid = q['question_id']
    for field in needed - {'answer'}:
        require(isinstance(q[field], str) and q[field].strip(), f'{qid}: empty {field}')
    require(q['difficulty'] in DIFFICULTIES and q['question_type'] in TYPES, f'{qid}: invalid type/difficulty')
    answer, options, kind = q['answer'], q.get('options', {}), q['question_type']
    require(isinstance(options, dict), f'{qid}: options must be an object')
    if kind in {'single_choice', 'multiple_choice'}:
        require(options and all(isinstance(k, str) and k and isinstance(v, str) and v.strip()
                                for k, v in options.items()), f'{qid}: invalid options')
        if kind == 'single_choice':
            require(isinstance(answer, str) and answer in options, f'{qid}: invalid single-choice answer')
        else:
            require(isinstance(answer, list) and answer and all(isinstance(x, str) for x in answer),
                    f'{qid}: invalid multiple-choice answer')
            require(len(answer) == len(set(answer)) and set(answer) <= options.keys(), f'{qid}: invalid options in answer')
    elif kind == 'true_false':
        require(isinstance(answer, str) and answer in {'正确', '错误'}, f'{qid}: invalid true/false answer')
    elif kind == 'composite_choice':
        require(isinstance(answer, dict) and answer and options, f'{qid}: invalid composite answer')
        covered = set()
        for group, choices in options.items():
            blanks = re.findall(r'\[\d+\]', group)
            require(blanks and isinstance(choices, dict) and choices and
                    all(isinstance(v, str) and v.strip() for v in choices.values()), f'{qid}: invalid composite options')
            require(not covered.intersection(blanks), f'{qid}: repeated composite blank')
            for blank in blanks:
                require(blank in answer and isinstance(answer[blank], str) and answer[blank] in choices,
                        f'{qid}: invalid answer for {blank}')
            covered.update(blanks)
        require(covered == answer.keys(), f'{qid}: missing/extra composite blanks')
    else:
        require(isinstance(answer, str) and answer.strip(), f'{qid}: empty text answer')


def review_reason(question, decisions):
    qid = question['question_id']
    decision = decisions.get(qid)
    if decision:
        if decision['fingerprint'] != fingerprint(question):
            return '题目内容已变化，原复核结论失效，需重新复核'
        return None if decision['status'] == 'approved' else decision['reason']
    if qid in {'DS156', 'DS113', 'OS085', 'OS217', 'OS029'}:
        return '旧版列入复核的题目，尚无匹配当前内容的复核结论'
    if any(word in question['explanation'] for word in ('PDF', '原文', '原题')):
        return '解析引用原标注/原题，尚无匹配当前内容的复核结论'
    return None


def grading_result(question, response):
    """Exact grading for objective questions; no inferred semantic text grading."""
    kind, key = question['question_type'], question['answer']
    if kind in {'fill_blank', 'short_answer'}:
        return True if response == key else None
    if kind == 'single_choice':
        return response.strip().upper() == key
    if kind == 'true_false':
        value = response.strip().upper()
        value = {'对': '正确', '是': '正确', 'T': '正确', '√': '正确',
                 '错': '错误', '否': '错误', 'F': '错误', '×': '错误'}.get(value, value)
        return value == key
    try:
        value = json.loads(response)
    except ValueError:
        return False
    if kind == 'multiple_choice':
        return (isinstance(value, list) and all(isinstance(v, str) for v in value)
                and len(value) == len(set(value)) and set(value) == set(key))
    return isinstance(value, dict) and value == key


def prepare(data_dir):
    data_dir = Path(data_dir).resolve()
    raw = {name: read_csv(data_dir, name) for name in CSV_FIELDS}
    questions = []
    for name in QUESTION_FILES:
        content = json.loads((data_dir / 'questions' / name).read_text(encoding='utf-8-sig'))
        require(isinstance(content, list) and all(isinstance(q, dict) for q in content), f'{name}: expected question array')
        questions.extend(content)
    for q in questions:
        validate_question(q)
    indices = {name: unique_index(rows, [CSV_FIELDS[name][0]], name)
               for name, rows in raw.items() if name != 'study_record'}
    unique_index(raw['study_record'], ['student_id', 'knowledge_id'], 'study_record')
    qindex = unique_index(questions, ['question_id'], 'question')
    students, courses = indices['student'], indices['course']
    points, links = indices['knowledge_point'], indices['question_knowledge']
    require(set(qindex) == set(links), 'question_knowledge must map every question exactly once')
    for student in students.values():
        require(all(student[f].strip() for f in CSV_FIELDS['student']), f'{student["student_id"]}: empty student field')
    for course in courses.values():
        course['total_chapters'] = int(course['total_chapters'])
        require(course['course_name'].strip() and course['total_chapters'] >= 0, 'invalid course')
    for point in points.values():
        require(point['course_id'] in courses and point['chapter'].strip() and point['knowledge_name'].strip(), 'invalid knowledge point')
        point['parent_id'] = point['parent_id'] or None
        point['difficulty'] = point['difficulty'] or None
        require(point['difficulty'] is None or point['difficulty'] in DIFFICULTIES, 'invalid knowledge difficulty')
        if point['parent_id']:
            parent = points.get(point['parent_id'])
            require(parent is not None and parent['course_id'] == point['course_id'] and parent['chapter'] == point['chapter'],
                    f'{point["knowledge_id"]}: invalid parent/course/chapter')
    ordered, remaining, done = [], list(points.values()), set()
    while remaining:
        ready = [p for p in remaining if p['parent_id'] is None or p['parent_id'] in done]
        require(ready, 'knowledge_point: cycle in parent relationships')
        ordered.extend(ready)
        done.update(p['knowledge_id'] for p in ready)
        remaining = [p for p in remaining if p['knowledge_id'] not in done]
    raw['knowledge_point'] = ordered
    for cid, course in courses.items():
        roots = [p for p in points.values() if p['course_id'] == cid and p['parent_id'] is None]
        require(len(roots) == course['total_chapters'], f'{cid}: total_chapters differs from root count')
    for qid, link in links.items():
        point = points.get(link['knowledge_id'])
        require(point is not None and point['parent_id'] is not None and point['course_id'] == link['course_id'],
                f'{qid}: invalid linked course/knowledge point')
        q = qindex[qid]
        require((q['course'], q['chapter'], q['knowledge_point']) ==
                (courses[link['course_id']]['course_name'], point['chapter'], point['knowledge_name']),
                f'{qid}: course/chapter/knowledge labels do not match')
    warnings = []
    for row in raw['answer_record']:
        rid = row['record_id']
        require(row['student_id'] in students and row['question_id'] in qindex, f'{rid}: unknown student/question')
        require(row['is_correct'] in {'0', '1'}, f'{rid}: is_correct must be 0/1')
        row['is_correct'], row['time_spent'] = int(row['is_correct']), int(row['time_spent'])
        require(row['time_spent'] >= 0 and row['user_answer'].strip(), f'{rid}: invalid duration/answer')
        parse_time(row['answer_time'], rid)
        graded = grading_result(qindex[row['question_id']], row['user_answer'])
        if graded is not None and int(graded) != row['is_correct']:
            warnings.append({'record_id': rid, 'question_id': row['question_id'],
                             'stored_is_correct': row['is_correct'], 'current_is_correct': int(graded)})
    for row in raw['study_record']:
        point = points.get(row['knowledge_id'])
        require(row['student_id'] in students and point is not None and point['parent_id'] is not None
                and point['course_id'] == row['course_id'], 'study_record: invalid student/course/knowledge')
        row['mastery_score'] = float(row['mastery_score'])
        require(math.isfinite(row['mastery_score']) and 0 <= row['mastery_score'] <= 1, 'invalid mastery score')
        require(row['study_status'] in {'not_started', 'learning', 'mastered'}, 'invalid study status')
        row['last_study_time'] = row['last_study_time'] or None
        timestamp = parse_time(row['last_study_time'], 'study_record', nullable=True)
        require((row['study_status'] == 'not_started' and timestamp is None and row['mastery_score'] == 0)
                or (row['study_status'] != 'not_started' and timestamp is not None), 'invalid snapshot status/time')
    review_file = data_dir / 'questions' / 'review_decisions.json'
    decisions = json.loads(review_file.read_text(encoding='utf-8')) if review_file.exists() else {}
    require(isinstance(decisions, dict) and set(decisions) <= qindex.keys(), 'invalid review decisions / unknown question')
    for qid, decision in decisions.items():
        require(isinstance(decision, dict) and decision.get('status') in {'approved', 'pending'}
                and isinstance(decision.get('fingerprint'), str) and re.fullmatch(r'[0-9a-f]{64}', decision['fingerprint'])
                and isinstance(decision.get('reason'), str) and decision['reason'].strip(), f'{qid}: invalid review decision')
    seen, stored_questions = {}, []
    for q in questions:
        cid = links[q['question_id']]['course_id']
        key = (cid, q['question'], dump(q.get('options', {})))
        stored_questions.append(dict(zip(QUESTION_FIELDS, (
            q['question_id'], cid, q['question_type'], q['difficulty'], q['question'],
            dump(q.get('options', {})), dump(q['answer']), q['explanation'], q['source'],
            q.get('knowledge_point_detail', ''), review_reason(q, decisions), seen.get(key)))))
        seen.setdefault(key, q['question_id'])
    tables = {name: rows for name, rows in raw.items() if name != 'study_record'}
    tables['question'] = stored_questions
    tables['study_record_snapshot'] = raw['study_record']
    paths = [data_dir / 'external' / (n + '.csv') for n in CSV_FIELDS]
    paths += [data_dir / 'questions' / n for n in QUESTION_FILES]
    if review_file.exists():
        paths.append(review_file)
    sources = {str(p.relative_to(data_dir)): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    return tables, {'source_sha256': sources, 'grading_warnings': warnings,
                    'text_grading_note': 'Non-exact free-text answers retain source grading; no semantic regrading.'}


def table_fields(table):
    if table == 'question':
        return QUESTION_FIELDS
    return CSV_FIELDS['study_record' if table == 'study_record_snapshot' else table]


def verify_rows(db, tables):
    """Compare every imported field, not just table counts."""
    for table, rows in tables.items():
        fields = table_fields(table)
        actual = db.execute('SELECT ' + ','.join(fields) + ' FROM ' + table).fetchall()
        expected = [tuple(row[field] for field in fields) for row in rows]
        require(Counter(tuple(r) for r in actual) == Counter(expected), f'{table}: imported rows differ from source')
    require(not db.execute('PRAGMA foreign_key_check').fetchall(), 'foreign key check failed')
    require(db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok', 'integrity check failed')


def load(db, data_dir):
    tables, report = prepare(data_dir)
    db.executescript(SCHEMA)
    order = ['student', 'course', 'knowledge_point', 'question', 'question_knowledge', 'answer_record', 'study_record_snapshot']
    with db:
        for table in order:
            fields = table_fields(table)
            db.executemany('INSERT INTO ' + table + ' (' + ','.join(fields) + ') VALUES (' +
                           ','.join(':' + f for f in fields) + ')', tables[table])
        verify_rows(db, tables)
    report.update({
        'schema_version': 2,
        'created_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'counts': {t: db.execute('SELECT COUNT(*) FROM ' + t).fetchone()[0] for t in order + ['practice_pool']},
        'review_pending': [r[0] for r in db.execute('SELECT question_id FROM question WHERE review_reason IS NOT NULL')],
        'duplicate_questions': [dict(question_id=r[0], duplicate_of=r[1]) for r in db.execute('SELECT question_id,duplicate_of FROM question WHERE duplicate_of IS NOT NULL')],
        'checks': {'full_row_comparison': 'passed', 'foreign_keys': 'passed', 'integrity': 'ok'},
    })
    return report


def build(data_dir, output):
    output = Path(output).resolve()
    report_path = output.with_suffix('.sync.json')
    require(not output.exists() and not report_path.exists(), 'Output database/report exists; choose a new name')
    output.parent.mkdir(parents=True, exist_ok=True)
    # All SQLite locks/writes stay on local temp storage, including on NFS workspaces.
    with tempfile.TemporaryDirectory(prefix='course-tutor-build-') as folder:
        local = Path(folder) / 'new.sqlite3'
        with closing(sqlite3.connect(str(local))) as db:
            report = load(db, data_dir)
        report['database_sha256'] = hashlib.sha256(local.read_bytes()).hexdigest()
        # Exclusive creation never replaces an existing target, even with racing builders.
        try:
            with output.open('xb') as target, local.open('rb') as source:
                shutil.copyfileobj(source, target)
                target.flush()
                os.fsync(target.fileno())
        except FileExistsError:
            raise ValueError('Output database already exists') from None
        except BaseException:
            output.unlink(missing_ok=True)
            raise
        try:
            with report_path.open('x', encoding='utf-8') as stream:
                stream.write(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        except BaseException:
            output.unlink()
            raise
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', type=Path, default=ROOT / 'data')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        report = build(args.data_dir, args.output)
    except (ValueError, KeyError, OSError, sqlite3.Error) as error:
        parser.exit(1, f'Build failed: {error}\n')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
