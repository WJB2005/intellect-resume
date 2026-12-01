"""规则引擎单元测试：不依赖网络，覆盖生成 / 优化 / 评分 / 匹配 / 面试 / 工具函数。"""

import unittest

from tests import cases, support


class SkillsTestCase(unittest.TestCase):
    def setUp(self):
        self.agent = support.rules_agent()

    def test_count_skills_supports_all_separators(self):
        self.assertEqual(self.agent._count_skills('Java\nMySQL\nRedis'), 3)
        self.assertEqual(self.agent._count_skills('Java, MySQL, Redis'), 3)
        self.assertEqual(self.agent._count_skills('Java，MySQL，Redis'), 3)
        self.assertEqual(self.agent._count_skills('Java；MySQL；Redis'), 3)
        self.assertEqual(self.agent._count_skills(''), 0)
        self.assertEqual(self.agent._count_skills(None), 0)
        self.assertEqual(self.agent._count_skills(123), 1)

    def test_normalize_split_comma_list_into_lines(self):
        text = self.agent._normalize_skills('Java, Python, MySQL', 'Java开发工程师')
        lines = [line for line in text.split('\n') if line.strip()]
        self.assertEqual(len(lines), 3)
        for line in lines:
            self.assertIn('：', line)

    def test_normalize_keeps_existing_line_format(self):
        source = 'Java：掌握集合与多线程\nMySQL：掌握索引优化'
        self.assertEqual(self.agent._normalize_skills(source, '后端'), source)

    def test_normalize_falls_back_for_unknown_skill(self):
        text = self.agent._normalize_skills('量子计算', '算法工程师')
        self.assertIn('量子计算：', text)
        self.assertIn('算法工程师', text)

    def test_detail_skills_hits_known_dictionary(self):
        text = self.agent._detail_skills(['Java', 'MySQL'], 'Java开发')
        self.assertIn('Spring Boot', text)
        self.assertIn('索引优化', text)

    def test_infer_skills_for_each_target(self):
        for target, keyword in cases.TARGET_SKILL_CASES:
            with self.subTest(target=target):
                self.assertIn(keyword, self.agent._infer_skills(target))


class GenerateRulesTestCase(unittest.TestCase):
    def setUp(self):
        self.agent = support.rules_agent()

    def test_generate_does_not_fabricate(self):
        """需求：没有实习/项目时绝对不能编造"""
        result = self.agent.generate_resume({'name': '李四', 'targetJob': '前端开发工程师', 'degree': '本科'})
        self.assertEqual(self.agent.last_mode, 'rules')
        self.assertEqual(result['experiences'], [])
        self.assertEqual(result['projects'], [])
        self.assertEqual(result['skills'], '')      # 不再根据岗位凭空推断技能
        self.assertTrue(result.get('selfEval'))

    def test_generate_keeps_user_content(self):
        data = cases.resume()
        result = self.agent.generate_resume(data)
        self.assertEqual(result['name'], data['name'])
        self.assertEqual(result['targetJob'], data['targetJob'])
        self.assertEqual(result['experiences'], data['experiences'])
        # 原数据不应被修改
        self.assertEqual(data['skills'], cases.RESUME_FULL['skills'])

    def test_optimize_prefixes_self_eval_and_experience(self):
        result = self.agent.optimize_resume({'name': '张三', 'targetJob': 'Java开发',
                                             'selfEval': '学习能力强，乐于沟通。',
                                             'experiences': [{'company': 'X', 'description': '订单系统开发'}]})
        self.assertTrue(result['selfEval'].startswith('具备'))
        self.assertIn('成长', result['selfEval'])
        self.assertTrue(result['experiences'][0]['description'].startswith('参与'))

    def test_optimize_does_not_invent_contribution(self):
        result = self.agent.optimize_resume({
            'targetJob': '后端开发',
            'projects': [{'name': '订单系统', 'role': '后端开发', 'description': 'Spring Boot 项目'}],
        })
        self.assertFalse(result['projects'][0].get('contribution'))

    def test_optimize_does_not_mutate_input(self):
        data = cases.resume()
        frozen = cases.resume()
        self.agent.optimize_resume(data)
        self.assertEqual(data, frozen)


class PolishExperienceTestCase(unittest.TestCase):
    def setUp(self):
        self.agent = support.rules_agent()

    def test_rules_mode_returns_original_with_notice(self):
        original = '我负责订单系统后端接口开发，用了 Spring Boot。'
        result = self.agent.polish_experience(original, 'Java开发工程师', ['Java'])
        self.assertEqual(result['text'], original)
        self.assertEqual(result['mode'], 'rules')
        self.assertIn('notice', result)

    def test_empty_text_rejected(self):
        with self.assertRaises(ValueError):
            self.agent.polish_experience('   ')


class ScoreRulesTestCase(unittest.TestCase):
    def setUp(self):
        self.agent = support.rules_agent()

    def test_score_uses_documented_weights(self):
        result = self.agent.score_resume(cases.resume())
        expected = int(result['contentScore'] * 0.3 + result['matchScore'] * 0.4
                       + result['expressionScore'] * 0.3)
        self.assertEqual(result['totalScore'], expected)
        self.assertEqual(self.agent.last_mode, 'rules')

    def test_score_full_resume_is_high(self):
        result = self.agent.score_resume(cases.resume())
        self.assertGreaterEqual(result['totalScore'], 80)
        self.assertIn('GPA', result['highlights'])
        self.assertIsInstance(result['suggestions'], str)

    def test_score_empty_resume_is_low_and_gives_suggestions(self):
        result = self.agent.score_resume({})
        self.assertEqual(result['totalScore'], 0)
        self.assertIn('缺少求职意向', result['suggestions'])
        self.assertIn('建议补充更多信息', result['highlights'])

    def test_skill_stack_highlight_needs_five_items(self):
        data = cases.resume(skills='Java：A\nMySQL：B\nRedis：C\nGit：D\nLinux：E\nDocker：F')
        result = self.agent.score_resume(data)
        self.assertIn('技能栈较为全面', result['highlights'])

    def test_score_handles_long_and_xss_resume(self):
        for data in (cases.RESUME_LONG, cases.RESUME_XSS, cases.RESUME_MULTILINGUAL):
            with self.subTest(case=data.get('name')):
                result = self.agent.score_resume(data)
                self.assertGreaterEqual(result['totalScore'], 0)
                self.assertLessEqual(result['totalScore'], 100)


class CompetitivenessTestCase(unittest.TestCase):
    def setUp(self):
        self.agent = support.rules_agent()

    def test_total_equals_average_of_dimensions(self):
        result = self.agent.analyze_competitiveness(cases.resume())
        self.assertGreater(result['totalRank'], 0)
        self.assertEqual(result['totalRank'], result['overallScore'])
        self.assertEqual(len(result['dimensions']), 5)
        average = round(sum(d['score'] for d in result['dimensions']) / 5)
        self.assertEqual(result['totalRank'], average)

    def test_percentile_in_range(self):
        for data in ({}, cases.resume(), cases.RESUME_MINIMAL, cases.RESUME_XSS):
            with self.subTest(case=data.get('name')):
                result = self.agent.analyze_competitiveness(data)
                self.assertGreaterEqual(result['percentile'], 5)
                self.assertLessEqual(result['percentile'], 95)
                self.assertIn('summary', result)
                self.assertEqual(result['source'], 'rule_based')

    def test_dimension_names(self):
        result = self.agent.analyze_competitiveness(cases.resume())
        self.assertEqual([d['name'] for d in result['dimensions']],
                         ['学历背景', '实习经验', '项目经历', '技能匹配', '证书奖项'])


class JDMatchTestCase(unittest.TestCase):
    def setUp(self):
        self.agent = support.rules_agent()

    def test_match_hits_and_gaps(self):
        result = self.agent.match_jd(cases.resume(), cases.JD_JAVA)
        self.assertEqual(result['source'], 'rule_based')
        self.assertIn('Java', result['matched'])
        self.assertIn('Docker', result['missing'])
        self.assertTrue(0 < result['matchScore'] <= 100)
        self.assertIn('补充', result['suggestions'])

    def test_match_without_jd_keywords(self):
        result = self.agent.match_jd(cases.resume(), cases.JD_NO_KEYWORDS)
        self.assertEqual(result['matchScore'], 5)
        self.assertTrue(result['missing'])

    def test_match_handles_xss_jd(self):
        result = self.agent.match_jd(cases.resume(), cases.JD_WITH_XSS)
        self.assertIn('Java', result['matched'])
        self.assertNotIn('<script>', ' '.join(result['matched']))

    def test_match_empty_jd(self):
        result = self.agent.match_jd(cases.resume(), cases.JD_EMPTY)
        self.assertTrue(result['suggestions'])


class InterviewQuestionsTestCase(unittest.TestCase):
    def setUp(self):
        self.agent = support.rules_agent()

    def test_generates_at_most_ten_questions(self):
        result = self.agent.generate_interview_questions(cases.resume())
        self.assertEqual(result['source'], 'rule_based')
        self.assertLessEqual(len(result['questions']), 10)
        self.assertGreaterEqual(len(result['questions']), 5)
        for item in result['questions']:
            self.assertIn('question', item)
            self.assertIn('reference', item)
            self.assertIn(item['type'], ('技术', '行为', '综合'))

    def test_questions_are_resume_aware(self):
        result = self.agent.generate_interview_questions(cases.resume())
        text = ' '.join(q['question'] for q in result['questions'])
        self.assertIn('某某科技', text)          # 实习公司
        self.assertIn('校园二手交易平台', text)   # 项目名

    def test_questions_without_skills(self):
        result = self.agent.generate_interview_questions(cases.RESUME_NO_SKILLS)
        self.assertGreaterEqual(len(result['questions']), 5)


class InterviewAgentTestCase(unittest.TestCase):
    def setUp(self):
        self.agent = support.rules_agent()
        self.interview = support.agent_module.InterviewAgent(resume_agent=self.agent)

    def test_start_interview_greets_candidate(self):
        result = self.interview.start_interview(cases.resume())
        self.assertIn('张三', result['message'])
        self.assertEqual(len(result['history']), 1)
        self.assertEqual(result['history'][0]['role'], 'assistant')
        self.assertEqual(self.agent.last_mode, 'rules')

    def test_chat_appends_two_messages(self):
        history = [{'role': 'assistant', 'content': '请做自我介绍'}]
        result = self.interview.chat('我叫张三，做过订单系统。', history, cases.resume())
        self.assertIn('message', result)
        self.assertEqual(len(result['history']), 3)
        self.assertEqual(result['history'][-2]['role'], 'user')

    def test_evaluate_good_answer_scores_higher_than_weak(self):
        good = self.interview.evaluate(cases.interview(), cases.resume())
        weak = self.interview.evaluate(cases.interview(cases.INTERVIEW_WEAK), cases.resume())
        self.assertGreater(good['score'], weak['score'])
        self.assertEqual(good['source'], 'rule_based')
        self.assertIn('note', good)
        self.assertTrue(good['note'])

    def test_evaluate_empty_history(self):
        result = self.interview.evaluate([], cases.resume())
        self.assertEqual(result['score'], 0)
        self.assertEqual(result['questions'], [])

    def test_qa_pairing_ignores_unpaired_turns(self):
        pairs = self.interview._build_qa_pairs(cases.INTERVIEW_UNPAIRED)
        self.assertEqual(len(pairs), 1)
        self.assertIn('图书管理系统', pairs[0]['answer'])

    def test_evaluate_question_review_fields(self):
        result = self.interview.evaluate(cases.interview(), cases.resume())
        self.assertEqual(len(result['questions']), 3)
        for item in result['questions']:
            self.assertIn('score', item)
            self.assertIn('comment', item)
            self.assertLessEqual(item['score'], 90)


class PayloadTestCase(unittest.TestCase):
    def setUp(self):
        self.agent = support.rules_agent()

    def test_prepare_payload_drops_photo_and_truncates(self):
        payload = self.agent._prepare_payload({
            'name': '张三',
            'photo': cases.PHOTO_DATA_URL,
            'selfEval': 'x' * 5000,
            'experiences': [{'company': str(i)} for i in range(20)],
            'projects': 'not-a-list',
        })
        self.assertNotIn('photo', payload)
        self.assertEqual(len(payload['selfEval']), 2000)
        self.assertEqual(len(payload['experiences']), 10)
        self.assertEqual(payload['projects'], 'not-a-list')

    def test_prepare_payload_handles_non_dict(self):
        self.assertEqual(self.agent._prepare_payload(None), {})
        self.assertEqual(self.agent._prepare_payload('abc'), {})

    def test_clean_json_variants(self):
        self.assertEqual(self.agent._clean_json('```json\n{"a": 1}\n```'), '{"a": 1}')
        self.assertEqual(self.agent._clean_json('结果如下：\n{"a": 1}\n以上'), '{"a": 1}')
        self.assertEqual(self.agent._clean_json('  plain  '), 'plain')

    def test_parse_json_response(self):
        self.assertEqual(self.agent._parse_json_response('{"a": 1}'), {'a': 1})
        self.assertIsNone(self.agent._parse_json_response('不是 JSON'))
        self.assertIsNone(self.agent._parse_json_response('[1, 2]'))
        self.assertTrue(self.agent.last_error)

    def test_postprocess_only_normalizes_skills(self):
        result = self.agent._postprocess({
            'targetJob': '后端开发',
            'skills': 'Java, MySQL',
            'projects': [{'name': '订单系统', 'role': '后端开发'}],
        })
        self.assertEqual(len([x for x in result['skills'].split('\n') if x.strip()]), 2)
        # 不再自动补造项目职责
        self.assertNotIn('contribution', result['projects'][0])

    def test_postprocess_passthrough_for_non_dict(self):
        self.assertEqual(self.agent._postprocess('abc'), 'abc')
        self.assertIsNone(self.agent._postprocess(None))


if __name__ == '__main__':
    unittest.main()
