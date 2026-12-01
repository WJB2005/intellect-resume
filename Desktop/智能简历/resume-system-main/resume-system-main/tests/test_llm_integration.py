"""
大模型链路测试（本地 Mock，不联网、不花钱）。

覆盖：
  - 正常返回 JSON 的解析与 mode 标记
  - 接口不支持 response_format 时的自动降级
  - 模型返回垃圾内容时回退规则模式
  - 4xx 不重试、5xx 重试
  - 连续失败后的熔断
  - 证件照不进入 prompt
"""

import json
import time
import unittest

from tests import cases, support


class LlmPathTestCase(unittest.TestCase):
    def setUp(self):
        self._servers = []
        self._agents = []

    def tearDown(self):
        for agent in self._agents:
            client = getattr(agent, 'client', None)
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass
        for server in self._servers:
            server.stop()

    def _mock(self, mode='auto'):
        server = support.MockLLM(mode).start()
        self._servers.append(server)
        return server

    def _agent(self, server, timeout=3.0):
        agent = support.llm_agent(server.base_url, timeout=timeout)
        self._agents.append(agent)
        return agent

    # ---------- 正常路径 ----------
    def test_score_uses_llm_result(self):
        server = self._mock('score')
        agent = self._agent(server)

        result = agent.score_resume(cases.resume())

        self.assertEqual(agent.last_mode, 'llm')
        self.assertEqual(result['totalScore'], support.SCORE_RESULT['totalScore'])
        self.assertEqual(len(server.requests), 1)
        self.assertIsNone(agent.last_error)

    def test_optimize_uses_llm_result_and_postprocesses(self):
        server = self._mock('optimize')
        agent = self._agent(server)

        result = agent.optimize_resume(cases.with_photo())

        self.assertEqual(agent.last_mode, 'llm')
        self.assertEqual(result['name'], support.OPTIMIZED_RESULT['name'])
        self.assertIn('：', result['skills'])              # 经过技能归一化
        self.assertNotIn('photo', result)

    def test_interview_evaluate_uses_llm(self):
        server = self._mock('evaluate')
        agent = self._agent(server)
        interview = support.agent_module.InterviewAgent(resume_agent=agent)

        result = interview.evaluate(cases.interview(), cases.resume())

        self.assertEqual(result['source'], 'llm')
        self.assertEqual(result['score'], support.EVALUATION_RESULT['score'])
        self.assertNotIn('note', result)                   # AI 模式不需要"规则模式"提示

    def test_interview_chat_uses_llm(self):
        server = self._mock('auto')
        agent = self._agent(server)
        interview = support.agent_module.InterviewAgent(resume_agent=agent)

        history = [{'role': 'assistant', 'content': '请做自我介绍'}]
        result = interview.chat('我叫张三，做过订单系统。', history, cases.resume())

        self.assertEqual(agent.last_mode, 'llm')
        self.assertTrue(result['message'])
        self.assertEqual(len(result['history']), 3)

    # ---------- JSON 模式降级 ----------
    def test_falls_back_when_response_format_unsupported(self):
        server = self._mock('auto')       # 带 response_format 时返回 400
        agent = self._agent(server)

        result = agent.score_resume(cases.resume())

        self.assertEqual(agent.last_mode, 'llm')
        self.assertEqual(result['totalScore'], support.SCORE_RESULT['totalScore'])
        self.assertGreaterEqual(len(server.requests), 2)

        with_format = [bool(r.get('response_format')) for r in server.requests]
        self.assertTrue(with_format[0], '首次请求应当尝试 JSON 模式')
        self.assertFalse(with_format[-1], '降级后不应再携带 response_format')

    # ---------- 回退规则模式 ----------
    def test_bad_json_falls_back_to_rules(self):
        server = self._mock('bad_json')
        agent = self._agent(server)

        result = agent.optimize_resume(cases.resume())

        self.assertEqual(agent.last_mode, 'rules')
        self.assertEqual(result['name'], cases.RESUME_FULL['name'])
        self.assertIn('JSON', agent.last_error)

    # ---------- 重试策略 ----------
    def test_client_error_is_not_retried(self):
        server = self._mock('http_400')
        agent = self._agent(server)

        result = agent.score_resume(cases.resume())

        self.assertEqual(agent.last_mode, 'rules')
        self.assertEqual(len(server.requests), 1, '4xx 不应重试')
        self.assertIsNotNone(result)

    def test_server_error_is_retried(self):
        server = self._mock('always_500')
        agent = self._agent(server)

        result = agent.score_resume(cases.resume())

        self.assertEqual(agent.last_mode, 'rules')
        self.assertEqual(len(server.requests), 2, '5xx 应当重试一次')
        self.assertIsNotNone(result)

    # ---------- 熔断 ----------
    def test_circuit_breaker_short_circuits_after_failures(self):
        # 指向一个不可达端口；把阈值降到 1 让测试更快
        agent = support.llm_agent('http://127.0.0.1:9/v1', timeout=0.3)
        agent.FAIL_THRESHOLD = 1
        self._agents.append(agent)

        start = time.time()
        first = agent.score_resume(cases.resume())
        first_cost = time.time() - start

        self.assertEqual(agent.last_mode, 'rules')
        self.assertFalse(agent._llm_available(), '失败后应进入熔断状态')
        self.assertTrue(first)

        start = time.time()
        agent.score_resume(cases.resume())
        second_cost = time.time() - start

        self.assertEqual(agent.last_mode, 'rules')
        self.assertLess(second_cost, 0.2, f'熔断后应立即返回，实际 {second_cost:.2f}s')
        self.assertLess(first_cost, 10)

    # ---------- 隐私 ----------
    def test_photo_never_sent_to_model(self):
        server = self._mock('optimize')
        agent = self._agent(server)

        agent.optimize_resume(cases.with_photo())

        self.assertTrue(server.requests)
        dumped = json.dumps(server.requests, ensure_ascii=False)
        self.assertNotIn('data:image', dumped)
        self.assertNotIn('base64', dumped)

    def test_prompt_contains_resume_content(self):
        server = self._mock('score')
        agent = self._agent(server)

        agent.score_resume(cases.resume())

        dumped = json.dumps(server.requests, ensure_ascii=False)
        self.assertIn('Java开发工程师', dumped)
        self.assertIn('校园二手交易平台', dumped)


if __name__ == '__main__':
    unittest.main()
