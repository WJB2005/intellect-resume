"""岗位研究测试：联网/知识库/本地三种来源、缓存、技能规范化、实习提示。"""

import json
import unittest

from tests import cases, support

import job_research


class RulesProfileTestCase(unittest.TestCase):
    def setUp(self):
        self.agent = support.rules_agent()
        self.title = 'Java开发工程师'
        support.db_module.delete_job_profile(self.title)
        # 规则模式测试不依赖真实网络：强制搜索返回空
        original = job_research.search_web
        job_research.search_web = lambda query, limit=5: []
        self.addCleanup(lambda: setattr(job_research, 'search_web', original))

    def test_local_profile_has_skills_and_duties(self):
        profile = job_research.build_profile(self.agent, self.title, force=True)

        self.assertEqual(profile['mode'], 'local')
        self.assertEqual(profile['modeText'], job_research.MODE_TEXT['local'])
        names = [item['name'] for item in profile['skills']]
        self.assertIn('Java', names)
        self.assertTrue(profile['responsibilities'])
        self.assertTrue(profile['summary'])
        self.assertEqual(profile['sources'], [])
        self.assertEqual(profile['jobTitle'], self.title)

    def test_profile_is_cached(self):
        calls = []
        original = job_research.search_web
        job_research.search_web = lambda query, limit=5: calls.append(query) or []
        try:
            first = job_research.build_profile(self.agent, self.title, force=True)
            second = job_research.build_profile(self.agent, self.title)
        finally:
            job_research.search_web = original

        self.assertEqual(len(calls), 1, '第二次应该命中缓存，不再搜索')
        self.assertEqual(first['jobTitle'], second['jobTitle'])
        self.assertIsNotNone(support.db_module.get_job_profile(self.title))

    def test_force_refresh_ignores_cache(self):
        calls = []
        original = job_research.search_web
        job_research.search_web = lambda query, limit=5: calls.append(query) or []
        try:
            job_research.build_profile(self.agent, self.title, force=True)
            job_research.build_profile(self.agent, self.title, force=True)
        finally:
            job_research.search_web = original
        self.assertEqual(len(calls), 2)

    def test_empty_title_rejected(self):
        with self.assertRaises(ValueError):
            job_research.build_profile(self.agent, '   ', force=True)

    def test_experience_hints(self):
        profile = job_research.build_profile(self.agent, self.title, force=True)
        hints = job_research.experience_hints(profile)
        self.assertTrue(hints)
        self.assertIn('name', hints[0])
        self.assertIn('hint', hints[0])
        self.assertLessEqual(len(hints), 8)

    def test_unknown_job_still_returns_fallback(self):
        profile = job_research.build_profile(self.agent, '量子考古工程师', force=True)
        self.assertTrue(profile['skills'])
        self.assertEqual(profile['mode'], 'local')


class LlmProfileTestCase(unittest.TestCase):
    def setUp(self):
        self._servers = []
        self.title = 'Java开发工程师'
        support.db_module.delete_job_profile(self.title)

    def tearDown(self):
        for server in self._servers:
            server.stop()

    def _agent(self, server):
        return support.llm_agent(server.base_url, timeout=3.0)

    def _mock(self, mode='job'):
        server = support.MockLLM(mode).start()
        self._servers.append(server)
        return server

    def _search_patch(self, results):
        original = job_research.search_web
        job_research.search_web = lambda query, limit=5: list(results)
        self.addCleanup(lambda: setattr(job_research, 'search_web', original))

    def test_web_mode_when_search_returns_results(self):
        server = self._mock('job')
        agent = self._agent(server)
        self._search_patch([{
            'title': 'Java开发工程师招聘',
            'url': 'https://example.com/job',
            'snippet': '要求熟悉 Java、Spring Boot、MySQL，了解 Redis',
        }])

        profile = job_research.build_profile(agent, self.title, force=True)

        self.assertEqual(profile['mode'], 'web')
        self.assertEqual(len(profile['sources']), 1)
        names = [item['name'] for item in profile['skills']]
        self.assertIn('Java', names)
        self.assertIn('Spring Boot', names)

        # 搜索结果应该真的被放进了 prompt
        sent = json.dumps(server.requests, ensure_ascii=False)
        self.assertIn('example.com/job', sent)
        self.assertIn('Spring Boot', sent)

    def test_knowledge_mode_without_search(self):
        server = self._mock('job')
        agent = self._agent(server)
        self._search_patch([])

        profile = job_research.build_profile(agent, self.title, force=True)
        self.assertEqual(profile['mode'], 'knowledge')
        self.assertEqual(profile['sources'], [])
        self.assertTrue(profile['skills'])

    def test_bad_json_falls_back_to_local(self):
        server = self._mock('bad_json')
        agent = self._agent(server)
        self._search_patch([])

        profile = job_research.build_profile(agent, self.title, force=True)
        # 大模型返回垃圾时不能报错，退回本地技能库
        self.assertEqual(profile['mode'], 'local')
        self.assertTrue(profile['skills'])

    def test_skills_are_normalized_and_deduped(self):
        server = self._mock('job')
        agent = self._agent(server)
        self._search_patch([])

        profile = job_research.build_profile(agent, self.title, force=True)
        names = [item['name'] for item in profile['skills']]
        self.assertEqual(len(names), len({name.lower() for name in names}))
        self.assertLessEqual(len(names), job_research.MAX_SKILLS)


if __name__ == '__main__':
    unittest.main()
