# 更新日志 (Changelog)

本项目所有重要更新与版本迭代均记录于此文档。

版本规范严格遵循 [语义化版本 2.0.0 (Semantic Versioning)](https://semver.org/lang/zh-CN/)，日志格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.0.0/)。

---

## [1.5.0] - 2026-12-20

### 新增 (Added)
- **`--common` / `--complex` 静默探测 JS 下载直链**：浏览器完成正常渲染与正文提取后，自动扫描可见的下载/安装控件、收集已有的安装包直链，并探测点击后才生成地址的按钮与下拉菜单。探测期间临时拦截 `window.open`、锚点点击与页面导航，同时通过 CDP 禁止真实文件下载，只记录目标 URL，不打开页面、不落盘安装包。结果自动去重，有结果时追加到 Markdown 末尾的 **下载链接** 章节，并通过 `ScrapeResult.downloads` 暴露结构化数据；无需任何额外 CLI 参数。

---

## [1.4.3] - 2026-12-02

### 修复 (Fixed)
- **彻底解决 Windows 下 `jeik upgrade` 后执行 `jeik fetch` 弹出空白黑框的问题**：`daemon_client._spawn_daemon()` 由 `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP` 改为 `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP`（复用 `hidden_subprocess_kwargs()`），避免 PyInstaller 单文件引导器拉起的子进程因无父控制台而重新分配可见的空白 `conhost.exe` 窗口。
- **完善 Windows 测试隔离**：在 `AutoUpdater` 抽出 `_ensure_windows_user_path()` 并在 `tests/test_updater_connectivity.py` 中拦截，避免跑 `pytest` 污染真实注册表 `User PATH`；同时为 `tests/test_browser_leak.py` 补全无窗口子进程参数。

---

## [1.4.2] - 2026-12-02

### 安全加固 (Security)
- **所有独立 HTTP 入口默认仅监听本机回环并收紧 CORS**：`jeik_web_fetch/fastapi_server.py`（`start_fastapi_server`）与 `jeik_web_fetch/server.py`（`run_server`）默认 `host` 由 `"0.0.0.0"` 改为 `"127.0.0.1"`，同时将 `Access-Control-Allow-Origin: *` 收紧为仅放行本机回环来源（`localhost`、`127.0.0.1`、`[::1]`），与 `jeik serve` 保持一致。

---

## [1.4.1] - 2026-12-02

### 修复 (Fixed)
- **修复 `scripts/install.ps1` 在 Windows PowerShell 5.1 下 `irm ... | iex` 报语法错误**：移除 `scripts/install.ps1` 文件头的 UTF-8 BOM（`EF BB BF`，PowerShell 5.1 `iex` 会将其识别成非法前置字符导致 `param(...)` 报错），显式开启 TLS 1.2、兼容空的用户 `PATH`，并以无 BOM UTF-8 写入 `~/.agents/skills/jeik-web-fetch/SKILL.md`。
- **`jeik upgrade` 自动修正 CLI 与缺失自动重装**：升级前自动停止槽位池避免文件占用，若在线安装脚本失败或标准路径 CLI（如 `~/.jeik/bin/jeik.exe`）不存在，自动走直连发行包下载并原子重装；每次升级自动校验并修复 `SKILL.md` 与 Windows 用户 `PATH`（`repair_cli_environment()`），后台巡检发现标准 CLI 缺失时也会自动重装。

---

## [1.4.0] - 2026-12-02

### 新增 (Added)
- **槽位多并发子租约与冷启动合并（`daemon_client.py`）**：单个浏览器槽位默认支持最多 `JEIK_SLOT_CONCURRENCY=4` 路独立 `BrowserContext` 并发租借（不再 1:1 排他锁死），并发冷启动时自动合并等待 `anchor`（`8863`）就绪，避免多进程抢跑同时拉起多个 Chrome。实测 4 路并发独立 `jeik fetch --common` 进程：冷启动总耗时由 `37.04s`（4 个 Chrome）降至 `28.87s`（1 个 Chrome），热池并发降至 `14.56s`（提速约 **2.54 倍**）。
- **两阶段通用多 Tab / Select 切换器原地展开**：零点击展开 DOM 内隐藏的 `[role="tabpanel"]` / `.vp-code-group` 面板，并支持在原位容器内遍历 Tab / Segmented / Radio / `<select>` / `[role="combobox"]` 一维与二维组合。
- **通用代码语言元数据与系统语言推断**：自动读取 `language-*` / `lang-*` / `highlight-*` / `brush-*` / `data-language` / `data-lang` / `data-code-lang` 并归一化别名（`c#`→`csharp`、`c++`→`cpp` 等），补充 `rust`、`c`、`cpp`、`csharp`、`typescript`、`yaml`、`http` 等保守语法推断。

### 修复 (Fixed)
- **原生 `.md` / 纯文本直通与 CommonMark 围栏状态机**：`--fast` 与 `--common` 模式命中 `text/markdown` / `text/plain` 响应时直接原样保存并仅剥离围栏框架属性（`theme={...}`、`expandable` 等），用 CommonMark 状态机替代脆弱正则切分，彻底解决 4 反引号及嵌套围栏缩进丢失问题。
- **HTML 代码块换行与缩进还原**：`<pre>` 提取自动剥离行号/复制按钮，基于 `<br>`、CSS 块级行布局（`display: block/flex/grid/list-item/table-row`）与 `raw`/`data-raw` 属性通用还原换行与缩进，并统一 `converter.py` 复用 `ContentTransformer`。
- **嵌套 Schema 树、内联防粘连、ARIA 噪音剥离与主体裁剪**：自底向上渲染嵌套 `openapi-schema__list-item` / `doc-collapse`，避免吞掉子字段；在非代码节点间注入语义空格/换行消除参数粘连；基于 WAI-ARIA 语义清除 `aria-hidden`、`.sr-only`、弹窗、操作按钮及纯切换提示（`显示 子属性`）；`--fast`/`--common` 统一 `<article>` 优先主体裁剪并增强 `Loading...` 骨架屏升级检测。
- **Windows 后台子进程静默化与 `install.ps1` 转义修复**：后台 `taskkill` / `powershell` / 无头浏览器统一附加 `CREATE_NO_WINDOW` 与 `SW_HIDE`；`scripts/install.ps1` 改用单引号 here-string（`@' ... '@`），修复 `` `b `` 被转义成 `\x08` 导致技能文档变成 `` ` ash `` 的问题。

---

## [1.3.1] - 2026-11-21

### 修复 (Fixed)
- **`jeik upgrade` 永远把当前版本显示成 1.0.0**：`get_current_version()` 在 `jeik_web_fetch.core` 里写的是 `from . import __version__`，实际导入的是 `core` 包（没有这个属性），异常被吞掉后回退到 `1.0.0`。导致每次升级都判定“需要升级”，后台更新线程还可能每 10 分钟重复安装同一版本。现改为读取 `jeik_web_fetch.__version__`（回退到发行包元数据），后台线程对同一远端版本只尝试一次。
- **`jeik upgrade` 出现 `UnicodeDecodeError: 'gbk' codec can't decode ...`**：安装脚本输出 UTF-8，而子进程按 Windows 本地编码解码。现固定 `encoding="utf-8", errors="replace"`。
- 守护存在活跃 CLI 租约时，后台自动更新不再执行，避免在抓取中途停掉 `serve`。

---

## [1.3.0] - 2026-11-21

### 新增 (Added)
- **`jeik pool status` / `jeik pool stop`**：查看或停止按需拉起的浏览器槽位池（端口、角色、PID、进程/租约状态、守护与浏览器健康、空闲 TTL、profile 路径）；手工启动的 `jeik serve` 只提示、不误杀。
- **租约心跳**：借出槽位期间按 `JEIK_POOL_LEASE_REFRESH`（默认 60s）续租，超过 300s 的长抓取不会再被并发调用当成空闲槽抢走。

### 优化与修复 (Changed & Fixed)
- **守护的空闲看门狗把 CLI 租约视为活动**：`jeik fetch` 走的是 CDP，不刷新 `_LAST_ACTIVITY`，以前可能在一个小时后、甚至抓取中途把浏览器收掉；现在按“最后一次使用”重新计满空闲窗口。
- **技术文档抓取通用化**（MiMo / MiniMax / DeepSeek / 火山 Ark / 千问 / ai-x / opencode / GitHub 实测）：
  - SPA 路由漂移防护：探索阶段不再点击链接与侧边栏展开器，每次点击校验 `location.href` 并 `history.back()`，无法恢复则放弃抓取而不是保存错误页面（MiniMax 接口概览曾被抽成「文生图」）。
  - 按可见面积 + 文本量选择 `<main>`，不会抽到隐藏的旧路由。
  - 代码块按行容器逐行重建（Prism / Shiki / Docusaurus），保留缩进与空行；无 `language-*` 标注时做保守语言推断。
  - Tab 识别覆盖 ARIA、Docusaurus `.tabs__item`、OpenAPI 代码项；只取当前可见代码块，重复内容不贴错语言。
  - 正文长度连续两次不变才算渲染完成；「场景示例」与「多语言代码示例」两个附录同时输出。
- **裸域名自动补全 scheme**：公网默认 https（显式 `:80` 为 http），本机/内网/无点号主机名默认 http；导航失败报告真实原因，不再伪造 `ERR_CONNECTION_TIMED_OUT`。
- **CLI 借用守护浏览器时使用临时 BrowserContext**：Cookie / Storage 完全隔离，用完即销毁。
- **Windows 安装器不再注册开机常驻黑窗**：删除旧版 `HKCU\...\Run` 自启项，守护改为按需无窗口拉起（`DETACHED_PROCESS` + `SW_HIDE`），并回收仍占用常驻 profile 的孤儿浏览器。
- **修复 Windows 上遗留 profile 永不清理**：`_profile_pids` 的 PowerShell 查询会匹配到自己，导致无 owner 标记的老目录一直被判定为“仍在使用”。

---

## [1.2.1] - 2026-10-31

### 修复 (Fixed)
- **浏览器池预热超时导致的无头浏览器泄漏**：`ScrapeEngine.ensure_started()` 原本用固定 40 次轮询等待 CDP 就绪，超时后直接抛出 `TimeoutError`，**却没有杀掉自己刚拉起的 Chromium**。由于 ASGI lifespan 在 `yield` 之前就启动失败，`stop()` 永远不会执行，浏览器被 reparent 到 PID 1 后常驻内存：每次启动失败泄漏一个完整无头浏览器（实测单实例 PSS ≈ 389MB、10 个进程）。叠加 `Restart=always` 后变成每几秒泄漏一个，最终耗尽整机内存。
  - 就绪轮询改为**墙钟截止时间**（`JEIK_BROWSER_START_TIMEOUT`，默认 45 秒）。连接被拒绝时 httpx 会立即返回，旧逻辑在负载高的机器上 4 秒就放弃，远早于 snap / 冷启动 Chromium 打开调试端口的时机。
  - 新增 `_reap_browser()`：kill + `wait()`（不留僵尸进程）+ 删除临时 profile，并在**所有失败路径**与 `stop()` 中调用。
  - FastAPI lifespan 在预热失败时先回收浏览器池，正常关闭则通过 `try/finally` 保证一定执行。
  - 历史遗留的 `fastapi_server.py` 中的 `BrowserPool` 存在完全相同的缺陷，已一并修复。
  - 新增 `tests/test_browser_leak.py` 回归测试，用“永不打开 CDP 端口的假浏览器”复现该失败路径。

---

## [1.2.0] - 2026-10-25

### 新增特性 (Added)
- **全新三档抓取模式分类 (3 Dedicated Fetch Modes)**：
  - `--fast` *(缺省 / Default)*：毫秒级极速静态探针直出（<200ms），零内存开销；若遇未水合的客户端 SPA 骨架屏自动自愈升级。
  - `--common`：无头浏览器完整深度渲染，专为复杂文档与前端 SPA（React、Vue、Next.js、Nuxt）设计，递归展开折叠节点并采集多语言代码用例。
  - `--complex`：深度反反爬对抗与浏览器接管，穿透 Cloudflare 5秒盾/Turnstile、验证码拦截与高风控风控检测，支持一键接管真实浏览器已登录标签页（`jeik open` / `jeik fetch --active-tab`）。
- **文档侧边栏树与相对路径自动绝对化**：自动识别 Docusaurus、Mintlify、VitePress、钉钉文档、Ant Design Tree、Ark 等主流文档系统的左侧目录树与接口分类，标准化 HTTP Method 标记（POST/GET/PUT/DELETE），并将所有相对链接转换为完整的绝对 HTTP/HTTPS URL，挂载为文末结构化导航附录。
- **多语言与多场景代码用例全量留存**：自动遍历并收集场景与语言选项卡（cURL、Python、Go、Node.js、Java）下的所有代码块与响应 JSON，杜绝后续 Tab 切换覆盖前序代码。
- **OpenAPI / Swagger 参数列表树形排版**：智能解析 API 结构体与参数项，分离字段名、类型、约束与描述，彻底杜绝字段挤压在一行的格式缺陷。
- **全站顶栏导航与商务/技术支持采集**：全面捕获顶栏超链接、企业支持邮箱、GitHub、Discord、Twitter 社区入口及备案版权信息。
- **Partial SSR 未水合组件智能识别与过滤**：识别带有未水合动态占位符（如 Loading...）的页面，自动升级至无头浏览器以抓取完整客户端渲染内容，并自动清除骨架屏与孤立的 Loading 占位节点。
- **无缝真实浏览器接管方案**：新增 `jeik open <URL>` 与 `jeik fetch --active-tab`，支持人工登录或完成滑块验证后 1 秒瞬间接管提取。
- **全英文 Agent Skill 规范**：将 `skill/SKILL.md` 全量重构为地道规范的纯英文版本，提升 Agent 工具生态解析度。

### 优化与修复 (Changed & Fixed)
- **高精度代码块识别过滤**：修复 Tailwind CSS 样式类（`text-[var(--color-highlight)]`）被误判为 Monaco 代码编辑器的缺陷，彻底清除虚假空代码块。
- **动态可用端口探测**：浏览器底层改为动态可用端口绑定，彻底杜绝多进程并发调用时的端口冲突。
- **自愈侧边栏根容器解析**：修复外部传入完整侧边栏片段时因查询子节点失败导致导航丢失的边界 Bug。

---

## [1.1.1] - 2026-09-27

### 修复与加固 (Fixed)
- **Windows GBK 编码与 Emoji 崩溃根治**：强制标准 I/O（`sys.stdout`、`sys.stderr`、`sys.stdin`）自动以 UTF-8 运行并注入 `SetConsoleOutputCP(65001)`，新增 `safe_print` 兜底保护，彻底杜绝 Windows GBK/cp936 管道下抓取包含 Emoji（如 `\U0001f468` 👨）及特殊多语言字符时触发的 `UnicodeEncodeError` 崩溃。
- **网络连接重置与不可达精准探测**：针对网络 reset/unreachable 错误返回明确错误原因与提示，杜绝生成空 Markdown 文件。
- **相对链接自动还原**：基于文档真实 `base_url` 自动将页面中的相对 URL 补全为规范的完整绝对 HTTP/HTTPS 链接。

### 新增特性 (Added)
- **超时与等待时间自定义参数**：CLI 暴露 `-t/--timeout` 与 `-w/--wait` 命令行参数，无缝支持高延迟弱网环境或重度 SPA 渲染需求。

### 性能优化 (Performance)
- **SPA 内容就绪动态侦听 (Dynamic Settle)**：引入轻量级 DOM 真实正文就绪探测，页面加载完成后提前进入提取，SPA 等待耗时平均缩减 50%。

### 构建与发布 (CI/CD)
- **PyInstaller 模块解析路径优化**：在 Release 工作流构建命令中追加 `--paths .`，确保各平台独立二进制打包无隐式依赖丢失。

---

## [1.1.0] - 2026-09-26

### 新增 (Added)
- **全新 Jeik CLI (`jeik`)**：推出统一极简的现代化终端命令行工具，支持开箱即用零配置抓取（`jeik fetch <url>`）。
- **绝对路径首行锚定机制**：抓取输出首部强制输出保存工件的绝对路径，彻底根治大模型 Agent 在终端截断后无法捞回全文或相对路径找不到文件的顽疾。
- **Agentic 深度自愈探索模式 (Deep Interactive Exploration)**：
  - 自动化步进平滑滚屏：自适应触发 `IntersectionObserver` 视口监听，激活页面深层懒加载与异步询价接口（彻底消灭“询价中…”）。
  - 隐式抽屉与弹窗自动采集器：智能识别“活动规则/细则/FAQ/须知”点击触发器，自动展开提取多达数万字的深层风控条款，并在文档底部作为附录全量挂载。
  - 动态 Tab 选项卡遍历：自动识别并循环派发点击未激活的选项卡，合并多分支条件渲染内容。
- **本质内容质量与特征分类器 (`ContentQualityClassifier`)**：彻底剔除生硬的域名黑白名单，基于文本密度（Text-to-Tag Ratio）与 SPA 挂载点骨架特征进行本质判别，静态高价值页面（如 GitHub、维基百科）1 秒内秒级直出，完全免开浏览器。
- **混合多线程/多协程并发引擎**：引入 `ThreadPoolExecutor` 专用计算线程池结合 `asyncio.Semaphore`，解决 Python GIL 下大页面 HTML 解析与正则提取卡死主事件循环的痛点，支持 `jeik fetch url1 url2 ... -j 4` 高并发并行抓取。
- **加密 DNS (DoH) 与自定义数字 DNS 支持**：支持 `--dns 8.8.8.8` 以及 `--dns https://1.1.1.1/dns-query`，且彻底解除任何内网（localhost / 127.0.0.1 / 192.168.x.x）的请求门禁。
- **一键自卸载命令**：集成 `jeik uninstall [-y]`，支持从当前系统中一键完整自清理。
- **跨平台纯二进制一键在线安装器**：新增 `scripts/install.sh` 与 `scripts/install.ps1`，纯净新机器一行命令自动装完。

### 优化与重构 (Changed)
- 全面自主品牌收敛：将所有核心函数与接口由 `firecrawl_fetch` 统一重命名为原生的 `jeik_fetch` 与 `fetch`。
- 清晰分层架构重构：严格划分为核心引擎层 `core/`、数据转换层 `transformers/`、存储管理层 `storage/` 以及服务传输层 `api/`。
- PyInstaller 全平台打包强化：自动收集 FastAPI、Uvicorn、Httpx 与 WebSockets 全量依赖，构建真正零 Python 环境依赖的独立单文件可执行文件。

---

## [1.0.0] - 2026-09-26

### 新增 (Added)
- Jeik-Web-Fetch 初始版本正式发布。
- 原生无头 Chromium CDP 会话控制引擎，解决单页应用（SPA / React / Vue）客户端异步渲染难题。
- 原生穿透提取 Monaco Editor 内存数据模型，攻克长代码框虚拟滚动导致的截断痛点。
- 生产级多维反爬探针绕过：抹除 `navigator.webdriver` 自动化标识、伪装 1920x1080 真实桌面视口、补齐 Chrome 插件与硬件语言结构。
- GFM 标准表格对齐线自动补全与语义化 Markdown 结构提取。
- 基于预热浏览器池的 FastAPI 异步高并发 HTTP 服务。
- 覆盖 Linux (x64, arm64)、macOS (Intel, Apple Silicon) 与 Windows (x64) 的多架构 GitHub Actions 自动化 CI/CD 发版流水线。
