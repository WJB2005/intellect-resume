"""
测试包。

只要导入本包，就会先完成环境隔离：
  - 使用临时数据库（不会碰 backend/resume_system.db）
  - 关闭大模型（不联网、不消耗 API 额度）
  - 注入固定的测试签名密钥

因此无论是 `python tests/run_tests.py`、`python -m unittest discover -s tests -t .`
还是 `pytest tests`，都会自动使用隔离环境。
"""

from . import support  # noqa: F401  （导入即完成环境变量设置）
