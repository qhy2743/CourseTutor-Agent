"""Database import and practice regression checks; all writes use local temp copies."""
import csv
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import build_db
import practice


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='course-tutor-tests-')
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.data = self.folder / 'data'
        for name in ('external', 'questions'):
            shutil.copytree(build_db.ROOT / 'data' / name, self.data / name)

    def csv_rows(self, name):
        with (self.data / 'external' / (name + '.csv')).open(encoding='utf-8-sig', newline='') as stream:
            return list(csv.DictReader(stream))

    def write_csv(self, name, rows):
        with (self.data / 'external' / (name + '.csv')).open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=build_db.CSV_FIELDS[name])
            writer.writeheader()
            writer.writerows(rows)

    def database(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        report = build_db.load(db, self.data)
        db.row_factory = sqlite3.Row
        return db, report

    def test_import_source_values_and_complex_answer_roundtrip(self):
        db, report = self.database()
        self.assertEqual({k: v for k, v in report['counts'].items() if k != 'practice_pool'}, dict(student=30, course=2, knowledge_point=59,
                         question=593, question_knowledge=593, answer_record=4856,
                         study_record_snapshot=1380))
        # Optional review decisions change eligibility; compare with actual stored decisions.
        eligible = [q['question_id'] for q in db.execute('SELECT * FROM question')
                    if q['question_type'] in ('single_choice', 'true_false')
                    and q['review_reason'] is None and q['duplicate_of'] is None]
        self.assertEqual(report['counts']['practice_pool'], len(eligible))
        self.assertEqual({r[0] for r in db.execute('SELECT question_id FROM practice_pool')}, set(eligible))
        self.assertEqual(report['grading_warnings'], [])
        self.assertEqual([dict(r) for r in db.execute('SELECT * FROM student ORDER BY student_id')],
                         sorted(self.csv_rows('student'), key=lambda r: r['student_id']))
        self.assertEqual([dict(r) for r in db.execute('SELECT * FROM question_knowledge ORDER BY question_id')],
                         sorted(self.csv_rows('question_knowledge'), key=lambda r: r['question_id']))
        for name in build_db.QUESTION_FILES:
            for q in json.loads((self.data / 'questions' / name).read_text()):
                row = db.execute('SELECT * FROM question WHERE question_id=?', (q['question_id'],)).fetchone()
                self.assertEqual(json.loads(row['answer_json']), q['answer'])
                self.assertEqual(json.loads(row['options_json']), q.get('options', {}))
                self.assertEqual(row['knowledge_point_detail'], q['knowledge_point_detail'])

    def test_snapshots_match_full_source_history(self):
        db, _ = self.database()
        history = defaultdict(list)
        for row in db.execute('SELECT a.*,m.knowledge_id FROM answer_record a JOIN question_knowledge m USING(question_id)'):
            history[(row['student_id'], row['knowledge_id'])].append(row)
        for snapshot in db.execute('SELECT * FROM study_record_snapshot'):
            rows = history[(snapshot['student_id'], snapshot['knowledge_id'])]
            score = (sum(r['is_correct'] for r in rows) + 1) / (len(rows) + 2) if rows else 0
            status = 'not_started' if not rows else 'mastered' if len(rows) >= 4 and score >= .8 else 'learning'
            self.assertEqual(snapshot['mastery_score'], round(score, 4))
            self.assertEqual(snapshot['study_status'], status)
            last = max((r['answer_time'] for r in rows), key=datetime.fromisoformat, default=None)
            self.assertEqual(snapshot['last_study_time'], last)

    def test_basic_profiles_courses_and_readonly_behavior(self):
        db, _ = self.database()
        before = db.total_changes
        expected = next(r for r in self.csv_rows('student') if r['student_id'] == 'S001')
        self.assertEqual(practice.get_student_profile(db, 'S001'), expected)
        self.assertEqual(practice.get_student_profile(db, ' S001 '), expected)
        courses = self.csv_rows('course')
        for course in courses:
            course['total_chapters'] = int(course['total_chapters'])
        self.assertEqual(practice.list_courses(db), sorted(courses, key=lambda r: r['course_id']))
        self.assertEqual(db.total_changes, before)
        self.assertFalse(db.in_transaction)

    def test_knowledge_structure_and_chapter_filters(self):
        db, _ = self.database()
        before = db.total_changes
        expected = self.csv_rows('knowledge_point')
        for row in expected:
            row['parent_id'] = row['parent_id'] or None
            row['difficulty'] = row['difficulty'] or None
        for cid in ('C001', 'C002'):
            result = practice.list_knowledge_points(db, cid)
            self.assertEqual(result, sorted([r for r in expected if r['course_id'] == cid], key=lambda r: r['knowledge_id']))
            ids = {r['knowledge_id'] for r in result}
            self.assertTrue(all(r['parent_id'] is None or r['parent_id'] in ids for r in result))
        chapter = '第二部分 进程管理'
        result = practice.list_knowledge_points(db, 'C002', chapter)
        self.assertEqual(result, sorted([r for r in expected if r['course_id'] == 'C002' and r['chapter'] == chapter], key=lambda r: r['knowledge_id']))
        self.assertTrue(result)
        self.assertEqual(practice.list_knowledge_points(db, 'C002', '不存在的章节'), [])
        self.assertEqual(practice.list_knowledge_points(db, 'C002', "' OR 1=1 --"), [])
        self.assertEqual(db.total_changes, before)

    def test_basic_queries_reject_invalid_or_unknown_identifiers(self):
        db, _ = self.database()
        for value in (None, '', '   ', 123):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    practice.get_student_profile(db, value)
                with self.assertRaises(ValueError):
                    practice.list_knowledge_points(db, value)
        with self.assertRaisesRegex(ValueError, '学生不存在'):
            practice.get_student_profile(db, 'UNKNOWN')
        with self.assertRaisesRegex(ValueError, '课程不存在'):
            practice.list_knowledge_points(db, 'C999')
        for chapter in ('', '  ', 123):
            with self.assertRaises(ValueError):
                practice.list_knowledge_points(db, 'C001', chapter)

    def test_cli_basic_queries_do_not_create_demo_or_write_answers(self):
        target = self.folder / 'basic-cli.sqlite3'
        build_db.build(self.data, target)
        before = target.read_bytes()
        script = str(Path(practice.__file__))
        cases = [(['--student-profile', 'S001'], lambda r: r['student_id'] == 'S001'),
                 (['--list-courses'], lambda r: [c['course_id'] for c in r] == ['C001', 'C002']),
                 (['--knowledge-points', '--course', 'C002', '--chapter', '第二部分 进程管理'],
                  lambda r: bool(r) and all(p['chapter'] == '第二部分 进程管理' for p in r))]
        for args, check in cases:
            result = subprocess.run([sys.executable, '-B', script, '--db', str(target)] + args,
                                    text=True, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(check(json.loads(result.stdout)))
        for args in (['--student-profile', 'UNKNOWN'], ['--chapter', '第一章 绪论'],
                     ['--list-courses', '--report', 'S001']):
            result = subprocess.run([sys.executable, '-B', script, '--db', str(target)] + args,
                                    text=True, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 2)
        self.assertEqual(target.read_bytes(), before)

    def test_duplicate_ids_rejected_without_output(self):
        students = self.csv_rows('student')
        self.write_csv('student', students + students[:1])
        target = self.folder / 'rejected.sqlite3'
        with self.assertRaisesRegex(ValueError, 'duplicate primary key'):
            build_db.build(self.data, target)
        self.assertFalse(target.exists())

    def test_unknown_and_cross_course_mapping_rejected(self):
        rows = self.csv_rows('question_knowledge')
        rows[0]['knowledge_id'] = 'KP_DOES_NOT_EXIST'
        self.write_csv('question_knowledge', rows)
        with self.assertRaisesRegex(ValueError, 'invalid linked'):
            build_db.prepare(self.data)
        rows[0]['knowledge_id'] = self.csv_rows('question_knowledge')[1]['knowledge_id']
        rows[0]['course_id'] = 'C002'
        self.write_csv('question_knowledge', rows)
        with self.assertRaisesRegex(ValueError, 'invalid linked'):
            build_db.prepare(self.data)

    def test_parent_cycle_rejected(self):
        rows = self.csv_rows('knowledge_point')
        root = next(r for r in rows if not r['parent_id'])
        leaf = next(r for r in rows if r['parent_id'] == root['knowledge_id'])
        root['parent_id'] = leaf['knowledge_id']
        self.write_csv('knowledge_point', rows)
        with self.assertRaisesRegex(ValueError, 'cycle'):
            build_db.prepare(self.data)

    def test_invalid_answer_and_timestamp_rejected(self):
        filename = self.data / 'questions' / build_db.QUESTION_FILES[0]
        questions = json.loads(filename.read_text())
        original = questions[0]['answer']
        questions[0]['answer'] = 'Z'
        filename.write_text(json.dumps(questions, ensure_ascii=False))
        with self.assertRaisesRegex(ValueError, 'single-choice'):
            build_db.prepare(self.data)
        questions[0]['answer'] = original
        filename.write_text(json.dumps(questions, ensure_ascii=False))
        answers = self.csv_rows('answer_record')
        answers[0]['answer_time'] = '2026-12-01T10:00:00'
        self.write_csv('answer_record', answers)
        with self.assertRaisesRegex(ValueError, 'timezone'):
            build_db.prepare(self.data)

    def test_existing_output_not_replaced(self):
        target = self.folder / 'protected.sqlite3'
        target.write_bytes(b'preserve existing file')
        with self.assertRaisesRegex(ValueError, 'exists'):
            build_db.build(self.data, target)
        self.assertEqual(target.read_bytes(), b'preserve existing file')

    def test_transaction_rolls_back_if_insert_fails(self):
        tables, report = build_db.prepare(self.data)
        tables['question'][0]['course_id'] = 'UNKNOWN'
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        with patch.object(build_db, 'prepare', return_value=(tables, report)):
            with self.assertRaises(sqlite3.IntegrityError):
                build_db.load(db, self.data)
        self.assertEqual(db.execute('SELECT COUNT(*) FROM student').fetchone()[0], 0)

    def test_grading_conflict_is_reported_not_rewritten(self):
        answers = self.csv_rows('answer_record')
        target = next(r for r in answers if r['question_id'] == 'DS001')
        target['is_correct'] = str(1 - int(target['is_correct']))
        self.write_csv('answer_record', answers)
        db, report = self.database()
        self.assertIn(target['record_id'], [r['record_id'] for r in report['grading_warnings']])
        stored = db.execute('SELECT is_correct FROM answer_record WHERE record_id=?', (target['record_id'],)).fetchone()[0]
        self.assertEqual(stored, int(target['is_correct']))

    def test_review_approval_invalidated_after_content_change(self):
        file = self.data / 'questions' / build_db.QUESTION_FILES[0]
        questions = json.loads(file.read_text())
        target = next(q for q in questions if q['question_id'] == 'DS113')
        # This test supplies its own approval, independent of the optional project manifest.
        manifest = self.data / 'questions' / 'review_decisions.json'
        decisions = json.loads(manifest.read_text()) if manifest.exists() else {}
        decisions['DS113'] = dict(status='approved', fingerprint=build_db.fingerprint(target), reason='Test fixture approval')
        manifest.write_text(json.dumps(decisions, ensure_ascii=False))
        tables, _ = build_db.prepare(self.data)
        approved = next(q for q in tables['question'] if q['question_id'] == 'DS113')
        self.assertIsNone(approved['review_reason'])
        target['explanation'] += ' 内容有更新。'
        file.write_text(json.dumps(questions, ensure_ascii=False))
        db, _ = self.database()
        self.assertIn('失效', db.execute("SELECT review_reason FROM question WHERE question_id='DS113'").fetchone()[0])
        self.assertEqual(db.execute("SELECT COUNT(*) FROM practice_pool WHERE question_id='DS113'").fetchone()[0], 0)

    def test_practice_submission_stats_mistakes_and_rejections(self):
        db, _ = self.database()
        drawn = practice.draw_questions(db, 'S001', 'C002', '同步', 3)
        self.assertEqual(len(drawn), 3)
        self.assertTrue(all('answer_json' not in q and 'options' in q for q in drawn))
        # Keep grading assertions deterministic even when the random draw contains only judgments.
        q = dict(db.execute("SELECT * FROM practice_pool WHERE course_id='C002' AND question_type='single_choice' ORDER BY question_id LIMIT 1").fetchone())
        q['options'] = json.loads(q['options_json'])
        key = json.loads(db.execute('SELECT answer_json FROM question WHERE question_id=?', (q['question_id'],)).fetchone()[0])
        before = db.execute('SELECT COUNT(*) FROM answer_record').fetchone()[0]
        self.assertTrue(practice.submit_answer(db, 'S001', q['question_id'], key.lower(), 25)['is_correct'])
        wrong = next(label for label in q['options'] if label != key)
        self.assertFalse(practice.submit_answer(db, 'S001', q['question_id'], wrong, 30)['is_correct'])
        self.assertEqual(db.execute('SELECT COUNT(*) FROM answer_record').fetchone()[0], before + 2)
        self.assertEqual(practice.recent_mistakes(db, 'S001', 'C002', 1)[0]['question_id'], q['question_id'])
        reports = practice.chapter_report(db, 'S001', 'C002')
        chapter = next(r for r in reports if r['chapter'] == q['chapter'])
        sql = db.execute('SELECT COUNT(*),SUM(a.is_correct) FROM answer_record a JOIN practice_pool p USING(question_id) WHERE a.student_id=? AND p.course_id=? AND p.chapter=?',
                         ('S001', 'C002', q['chapter'])).fetchone()
        self.assertEqual((chapter['attempts'], chapter['correct']), tuple(sql))
        with self.assertRaises(ValueError):
            practice.submit_answer(db, 'S001', q['question_id'], 'Z')
        with self.assertRaises(sqlite3.IntegrityError):
            practice.submit_answer(db, 'UNKNOWN', q['question_id'], key)
        self.assertEqual(db.execute('SELECT COUNT(*) FROM answer_record').fetchone()[0], before + 2)
        tf = db.execute("SELECT question_id,answer_json FROM question WHERE question_id IN (SELECT question_id FROM practice_pool) AND question_type='true_false' LIMIT 1").fetchone()
        alias = 'T' if json.loads(tf['answer_json']) == '正确' else 'F'
        self.assertTrue(practice.submit_answer(db, 'S001', tf['question_id'], alias)['is_correct'])

    def test_cli_demo_user_and_readonly_report(self):
        target = self.folder / 'cli.sqlite3'
        build_db.build(self.data, target)
        script = str(Path(practice.__file__))
        result = subprocess.run([sys.executable, '-B', script, '--db', str(target), '--course', 'C002', '--topic', '死锁', '--count', '1'],
                                input='Q\n', text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        with closing_connection(target) as db:
            self.assertEqual(db.execute("SELECT student_name FROM student WHERE student_id='DEMO'").fetchone()[0], '测试用户')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM answer_record').fetchone()[0], 4856)
        report = subprocess.run([sys.executable, '-B', script, '--db', str(target), '--report', 'S001', '--course', 'C001'],
                                text=True, capture_output=True, timeout=10)
        self.assertEqual(report.returncode, 0, report.stderr)
        self.assertIn('S001', report.stdout)


def closing_connection(path):
    from contextlib import closing
    return closing(sqlite3.connect(str(path)))


if __name__ == '__main__':
    unittest.main()
