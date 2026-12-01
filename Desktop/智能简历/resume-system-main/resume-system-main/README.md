# 📝 应届生智能简历生成与优化系统

> 面向应届毕业生的简历工作台：手动填写、实时预览、AI 生成 / 优化 / 评分、JD 匹配、模拟面试、竞争力分析，一站式完成。

---

## 📁 项目结构

```
resume-system/
├── frontend/
│   ├── home.html          # 着陆页
│   ├── index.html         # 简历工作台（填写 + 实时预览 + 全部 AI 功能）
│   ├── login.html         # 登录
│   ├── register.html      # 注册
│   └── profile.html       # 个人中心（资料、简历存档、改密、注销）
├── backend/
│   ├── server.py          # Flask 后端：路由、鉴权、限流、输入裁剪、文件上传
│   ├── agent.py           # AI Agent：优化 / 生成 / 评分 / 面试 / JD 匹配 / 竞争力
│   ├── job_research.py    # 岗位研究：联网搜索 + 大模型整理岗位要求
│   ├── project_analyzer.py# 项目文件分析：只提取文件里真实存在的内容
│   ├── file_parser.py     # 文件解析：txt/md/代码/docx/pdf/zip
│   ├── skills.py          # 技能词典与匹配工具
│   ├── db.py              # SQLite 数据层：用户、令牌、简历、岗位缓存
│   ├── requirements.txt   # 运行依赖
│   ├── .env.example       # 大模型 + 搜索配置模板（复制为 .env 后填写）
│   └── resume_system.db   # 首次启动自动创建的本地数据库（不要提交/外发）
├── tests/                 # 测试集（标准库 unittest，无需额外依赖）
├── start.bat              # Windows 一键启动（推荐）
├── start.ps1              # PowerShell 启动脚本
├── render.yaml            # Render 部署示例
└── README.md
```

---

## 🚀 快速开始

### 第一步：安装 Python
要求 Python 3.8+（推荐 3.10+）。终端执行 `python --version` 验证。

### 第二步：启动
**方式一（推荐）：** 双击 `start.bat`

启动脚本的行为：
1. 先检查系统 Python 是否已装齐依赖（`flask / flask-cors / PyJWT / openai / python-dotenv`），**齐全就直接启动，不建虚拟环境**
2. 只有缺依赖时，才创建 `.venv` 并安装；安装用的临时目录放在 `backend\.pip-tmp`，装完自动删除
3. 每次启动都会清理上次中断安装可能留下的 `pip-*` 空目录
4. 不生成 `__pycache__`，启动后目录保持干净

> `start.bat` 本身只是启动器，真正的逻辑在同目录的 `start.ps1`（UTF-8 with BOM，兼容 Windows PowerShell 5.1）。
> 修改 `start.ps1` 时请保持该编码，否则中文提示会乱码。
> 可选参数：`set PORT=8080` 改端口、`set NO_BROWSER=1` 不自动开浏览器。

**方式二（手动）：**
```bash
cd backend
pip install -r requirements.txt
python server.py
```

### 第三步：打开浏览器
访问 **http://127.0.0.1:5001**（注意端口是 **5001**，不是 5000）

> 端口/地址可用环境变量覆盖：`set PORT=8080`、`set HOST=0.0.0.0`（默认只监听本机，局域网访问请谨慎）


---

## ⚙️ 两种运行模式

| 模式 | 说明 |
|---|---|
| 本地规则模式（默认） | 无需 API Key，使用内置规则做技能细化、项目职责生成、评分等，效果有限 |
| 大模型模式 | 在 `backend/.env` 填写 Key 后启用，支持 OpenAI 兼容接口（OpenAI / DeepSeek / 通义千问 / 智谱 / 豆包等） |

配置方式：
```bash
cd backend
copy .env.example .env    # Windows
```
然后编辑 `.env`：`USE_LLM=true`、`LLM_API_KEY=...`、`LLM_BASE_URL=...`、`LLM_MODEL_NAME=...`

> ⚠️ **`.env` 里是你的私钥，不要提交、不要打包发给别人。** 一旦外泄请立刻去平台吊销重发。
> 未配置 Key 或调用失败时，系统会自动降级到规则模式，并在界面上明确标注"本地规则模式"，不会假装 AI 成功。

---

## 🔧 功能一览

| 功能 | 说明 |
|---|---|
| 📝 简历填写 | 分区填写个人信息、教育、实习、项目、技能、自我评价，自动保存草稿 |
| 👁️ 实时预览 | 三套模板（经典 / 现代 / 精美）即时预览，A4 尺寸打印 |
| 🎯 目标岗位 | **自由输入**任意岗位名称（不再限制下拉选项），失焦/点按钮自动获取该岗位要求 |
| 🔍 岗位研究 | 联网搜索 + 大模型整理：岗位概述、核心技能、常见职责、参考来源；结果缓存 7 天 |
| 💡 实习写作提示 | 根据岗位技能生成提示，可一键插入实习描述（明确标注"请改成真实经历"）；也可让 AI 只润色措辞 |
| 📄 项目文件分析 | 上传 PDF / Word(.docx) / 文本 / 代码 / zip，自动提取项目信息并对照岗位技能，**只填文件里真实存在的内容** |
| 🤖 AI 生成 | 只整理用户已填写的资料；**没有实习/项目就保持空白，绝不编造** |
| ✨ AI 优化 | 只做措辞优化与技能格式整理，不新增经历、项目或技能 |
| 📊 简历评分 | 内容完整度 / 岗位匹配度 / 表达专业度三维评分 + 具体建议 |
| 🎤 模拟面试 | 多轮对话式面试 + 结束后专业评价 |
| 🎯 JD 匹配 | 粘贴岗位 JD，输出匹配度、已匹配点、缺失项与修改建议 |
| 📋 面试题生成 | 根据简历（可结合 JD）生成 10 道高频题 + 参考答案 |
| 🏆 竞争力分析 | 学历 / 实习 / 项目 / 技能 / 证书五维竞争力评估 |
| 📥 导出 PDF | 浏览器打印，A4 排版，条目不会跨页劈开 |
| 🔐 账号体系 | 注册登录（JWT + 摘要入库）、资料修改、改密、注销、删除账户 |

> **不编造原则**：生成与优化只使用你提供的信息；项目文件分析会做"事实校验"，模型提到但文件里没出现的技术会被整句丢弃并提示。
> 岗位要求只是"参考提示"，不会自动写成你的技能或经历 —— 技能需要你自己点击确认加入。

### 岗位研究配置（可选）

不配置也能用：会退化为"大模型知识"或"内置岗位技能库"。想要更准的联网结果，可在 `.env` 配置搜索服务：

```ini
SEARCH_PROVIDER=auto      # auto / tavily / bocha / serper / bing / off
TAVILY_API_KEY=...        # 任选其一，也可以都不填（走 Bing 免 Key 兜底）
BOCHA_API_KEY=...
SERPER_API_KEY=...
```

| `mode` | 含义 |
|---|---|
| `web` | 联网搜索到了结果，并由大模型整理 |
| `knowledge` | 没搜到结果/未配置搜索，由大模型基于通用知识整理 |
| `local` | 大模型不可用，使用内置岗位技能库（最保守） |

---

## 🔌 接口速查

| 方法 | 路径 | 鉴权 | 说明 |
|---|---|---|---|
| POST | `/api/register` | — | 注册 |
| POST | `/api/login` | — | 登录，返回 JWT |
| POST | `/api/logout` | ✅ | 注销并吊销当前令牌 |
| GET/PUT | `/api/user/profile` | ✅ | 读取/更新资料 |
| PUT | `/api/user/password` | ✅ | 修改密码（改密后旧令牌全部失效） |
| DELETE | `/api/user` | ✅ | 删除账户（级联删除简历与令牌） |
| GET/POST | `/api/user/resumes` | ✅ | 简历列表 / 保存（带 `resumeId` 则更新） |
| GET/PUT/DELETE | `/api/resumes/<id>` | ✅ | 简历详情 / 更新 / 删除 |
| POST | `/api/optimize` | 限流 | AI 优化 |
| POST | `/api/generate` | 限流 | AI 生成 |
| POST | `/api/score` | 限流 | AI 评分 |
| POST | `/api/match-jd` | 限流 | JD 匹配 |
| POST | `/api/interview-questions` | 限流 | 面试题生成 |
| POST | `/api/competitiveness` | 限流 | 竞争力分析 |
| POST | `/api/interview/start` · `/chat` · `/evaluate` | 限流 | 模拟面试 |
| POST | `/api/job-research` | 限流 | 输入岗位名称 → 联网搜索并整理岗位要求 |
| POST | `/api/project/analyze` | 限流 | 上传项目文件（multipart）→ 提取真实项目信息 |
| POST | `/api/experience/polish` | 限流 | 润色实习描述（只改措辞，不新增事实） |
| GET | `/api/health` | — | 健康检查（是否启用大模型） |
| GET | `/api/test-ai` | 限流 | 大模型连通性自测 |

AI 接口统一返回 `{ success, data, mode }`，`mode` 为 `llm`（真 AI）或 `rules`（本地规则），前端据此提示。

> 想让 AI 接口必须登录后使用：启动前设置 `REQUIRE_LOGIN_FOR_AI=1`。

---

## 🔒 安全设计说明

- **令牌**：JWT 带 `iat/exp`，数据库只存 SHA-256 摘要；注销/改密即失效
- **密钥**：`JWT_SECRET_KEY` 优先取环境变量；未设置时自动生成并保存到 `backend/.jwt_secret`（已 gitignore）
- **跨域**：只放行本机来源，可用 `ALLOWED_ORIGINS` 覆盖
- **限流**：AI 接口按 IP 滑动窗口限流，登录/注册也有频率限制
- **输入**：请求体上限 2MB，各字段截断，证件照 base64 不进入大模型 prompt
- **输出**：前端所有用户/AI 内容统一 HTML 转义，防止 XSS
- **数据库**：外键级联、WAL 模式；列表接口不返回证件照

---

## 🧪 测试

测试集用**标准库 unittest** 写成，**不需要安装任何额外依赖**：

```bash
cd resume-system-main
python tests/run_tests.py          # 跑全部（约 20~25 秒）
python tests/run_tests.py -v       # 打印每个用例
python tests/run_tests.py tests.test_agent_rules                    # 只跑某个模块
python tests/run_tests.py tests.test_api_auth.AuthFlowTestCase      # 只跑某个类
```

> 装了 pytest 的话也可以：`pytest tests -v`（用例是 unittest 风格，pytest 能直接收集）。
> 不装 pytest 完全不影响，`run_tests.py` 就是入口。

| 文件 | 覆盖内容 |
|---|---|
| `tests/cases.py` | 测试数据：完整/最小/空/超长/多语言/XSS/含照片简历、多份 JD、多组面试对话、项目文件文本 |
| `tests/support.py` | 环境隔离（临时数据库 + 关闭大模型）、测试客户端、文件上传助手、Mock 大模型服务 |
| `tests/test_agent_rules.py` | 技能归一化、生成/优化（**不编造**）、评分权重、竞争力、JD 匹配、面试题、面试评价、输入裁剪 |
| `tests/test_db.py` | 用户/令牌/简历 CRUD、令牌摘要存储、过期清理、外键级联、越权保护 |
| `tests/test_api_auth.py` | 注册/登录/改密/注销/删号、无效令牌、限流、CORS、安全响应头 |
| `tests/test_api_resume.py` | 简历增删改查、照片隔离、排序、越权与伪造 `resumeId`、XSS/多语言/超长内容 |
| `tests/test_api_ai.py` | AI 接口返回结构与 `mode` 标记、异常输入、2MB 限制、404 语义 |
| `tests/test_api_new_features.py` | 岗位研究、项目文件上传分析、实习描述润色的接口行为 |
| `tests/test_job_research.py` | 岗位研究三种来源（web/knowledge/local）、缓存、技能规范、实习提示 |
| `tests/test_project_analyzer.py` | txt/docx/zip 解析、真实内容提取、**反编造事实校验**、垃圾 JSON 回退 |
| `tests/test_llm_integration.py` | Mock 验证大模型链路：JSON 模式降级、垃圾输出回退、4xx 不重试/5xx 重试、熔断、照片不外传 |
| `tests/test_frontend_static.py` | 前端静态检查：同源地址、转义覆盖、照片剥离、打印分页、id/事件引用、新功能 UI、配置安全 |

测试特性：
- **使用临时 SQLite**，不会碰 `backend/resume_system.db`
- **强制 `USE_LLM=false`**，全程不联网、不消耗 API 额度；大模型相关逻辑用本地 Mock 服务验证
- 岗位研究的测试会临时替换搜索函数，不会真的访问网络
- 每个用例独立 IP，避免互相触发接口限流
- 当前规模：**193 个用例**（有 Node.js 时额外做 JS 语法检查，没有则跳过）


---

## ☁️ 部署到 Render（可选）

`render.yaml` 已给出示例配置，部署前请确认：
1. 在 Render 环境变量里设置 `JWT_SECRET_KEY`、`LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL_NAME`
2. **免费实例的文件系统是临时的，SQLite 数据会在每次部署后清空**；正式使用请改用 Postgres 或挂载持久磁盘
3. 启动命令：`gunicorn --chdir backend server:app --bind 0.0.0.0:$PORT --workers 2 --threads 4 --worker-class gthread`

---

## ❓ 常见问题

**Q：端口 5001 被占用？**
`start.bat` 会自动结束占用该端口的监听进程；也可以手动 `netstat -ano | findstr :5001` 查 PID 后处理。

**Q：AI 按钮点了没反应 / 提示"本地规则模式"？**
检查 `backend/.env` 的 Key 与模型名；打开 http://127.0.0.1:5001/api/test-ai 可看具体错误（需登录）。后端控制台日志里也会打印失败原因。

**Q：为什么生成的内容标注"内容为虚构"？**
AI 生成的实习/项目属于示例内容，投递前务必替换成真实经历——简历造假风险由使用者承担。

**Q：数据存在哪？**
全部在本地 `backend/resume_system.db`；证件照以 base64 存在简历记录里。导出/备份直接复制该文件即可。
