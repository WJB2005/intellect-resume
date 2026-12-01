#!/usr/bin/env python
"""
测试入口（不依赖 pytest）。

用法：
    python tests/run_tests.py                # 跑全部
    python tests/run_tests.py -v             # 每个用例都打印
    python tests/run_tests.py tests.test_agent_rules          # 只跑某个模块
    python tests/run_tests.py tests.test_api_auth.AuthFlowTestCase  # 只跑某个类

说明：
    - 测试使用临时 SQLite 数据库，不会动 backend/resume_system.db
    - 强制关闭大模型（USE_LLM=false），不会联网、不会消耗额度
    - 大模型链路用本地 Mock 服务验证
"""

import argparse
import os
import sys
import time
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)


def main():
    parser = argparse.ArgumentParser(description='智能简历系统测试')
    parser.add_argument('names', nargs='*', help='指定要运行的模块/类（默认全部）')
    parser.add_argument('-v', '--verbose', action='store_true', help='输出每个用例')
    parser.add_argument('-p', '--pattern', default='test_*.py', help='文件匹配模式')
    parser.add_argument('-q', '--quiet', action='store_true', help='只输出失败信息')
    args = parser.parse_args()

    loader = unittest.TestLoader()
    if args.names:
        suite = loader.loadTestsFromNames(args.names)
    else:
        suite = loader.discover(os.path.join(PROJECT_ROOT, 'tests'),
                                pattern=args.pattern,
                                top_level_dir=PROJECT_ROOT)

    verbosity = 1 if args.quiet else (2 if args.verbose else 1)
    runner = unittest.TextTestRunner(verbosity=verbosity, buffer=(verbosity == 2))
    started = time.time()
    result = runner.run(suite)
    elapsed = time.time() - started

    total = result.testsRun
    failed = len(result.failures) + len(result.errors)
    skipped = len(result.skipped)
    print()
    print('=' * 60)
    print(f'  用例总数：{total}    通过：{total - failed - skipped}    '
          f'失败/错误：{failed}    跳过：{skipped}')
    print(f'  耗时：{elapsed:.2f}s    数据库：临时文件（不污染真实数据）')
    print('=' * 60)

    if failed:
        print('\n失败明细：')
        for case, trace in result.failures + result.errors:
            print(f'\n--- {case} ---')
            print(trace)

    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())
