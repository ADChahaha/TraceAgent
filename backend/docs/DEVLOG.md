## 2026-12-04 切换读路径至第 1 层 `AsyncKnowledgeStore`，移除 `document_view.py` 与 `ReadBlocks`

- 会话只读通道 `backend/services/session_files.py` 不再下载 `documents.zip` 与调用 `document_service` 的 `ReadBlocks` gRPC，改为通过 `backend/main.py` 注入的 `AsyncKnowledgeStore` 直接查询 `/kb/{bucket}/documents`、`/read`、`/documents/full` 与 `/read-blocks`，并移除 `backend/services/document_view.py` 及 `DocumentGateway.read_blocks`。
- `list_documents` 保留 `InvalidKnowledgePathError -> ValidationError(422)`、`KnowledgeBaseNotFoundError -> NotFoundError(404)` 与 `KnowledgeStoreError -> DocumentServiceError(502)` 映射；`frontend/` 的 API 路径与 JSON 字段结构保持 100% 不变。

验证：`backend/tests` 全量 124 项通过（含基于真实 `storage` ASGI 传输的 `test_full_document.py`），5 服务实测端到端通过。

## 2026-11-25 依赖倒置（DIP）边界收口与 300 行模块化拆分

- 依赖倒置与分层收口：新增 [protocols.py](../services/protocols.py) 定义 `DatabaseProtocol`、`AgentGateway` 与 `DocumentGateway` 抽象协议；新增 [session_catalog.py](../services/session_catalog.py) 承接 `GET /chat/sessions` 查询，消除 `routes/chat.py` 跳过 `services` 直连 `crud` 的跨层违规；`SessionManager` 移除内部局部 `build_s3_object_store()` 具体构造，改由装配根 [main.py](../main.py) 统一注入 `ObjectStore`。
- 300 行模块化拆分：将 `session_manager.py` 拆分为 `session_manager.py`、`session_resource_mixin.py`、`session_files.py` 与 `session_title_worker.py`（同时清除重复定义的 `_handle_detach`）；将 `crud/crud.py` 按表职责拆分为 `sessions.py`、`resources.py`、`turns.py` 与兼容聚合入口 `crud.py`；将 `test_session_manager.py` 拆分为 `session_fakes.py`、`test_session_manager.py`、`test_session_manager_cancel.py` 与 `test_session_manager_recovery.py`。

验证：`backend/tests` 全量 124 项通过，`python3 scripts/check_architecture.py` 0 违规。

## 2026-11-25 对外 HTTP 与轮次错误脱敏为英文用户提示

- 新增 [backend/services/user_errors.py](../services/user_errors.py)，由 [errors.py](../routes/errors.py)、[chat.py](../routes/chat.py) 与 [turn_runtime.py](../services/turn_runtime.py) 在对外出口统一把文档/问答 gRPC 错误、参数/配额/冲突/缺失错误以及模型超时/限流/断流映射为具体、可操作的英文提示，不再向浏览器响应体和 SSE 事件透出 `gRPC`、`ipv4:127.0.0.1`、端口号、Python 包名或 Pydantic 堆栈；原始异常通过服务端 `logging` 完整保留。
- 同步更新 [backend/routes/DECISIONS.md](../routes/DECISIONS.md) 并新增 [test_user_errors.py](../tests/test_user_errors.py)。

验证：`backend/tests`、`scripts/tests`、`.github/tests` 共 127 项通过；真实服务复现文档服务不可达与代理初始化报错时，HTTP 502 与 SQLite `chat_turns.error` 均为脱敏英文文案，服务端日志完整保留原始技术细节。

## 2026-11-25 修复 SessionManager 损坏关闭段错误与测试空闲时钟假设

- 故障收口：`SessionManager.fail()` 清空 `self.runtime` 时同时将脱离的 `runtime.task` 与 `recovery_task` 登记到 `_background_tasks`，`_run()` 对损坏状态下的 `stop` 命令放行执行 `_handle_stop()`，`close()` 在退出前排干全部后台任务，避免主线程 `database.close()` 与工作线程 SQLite 查询并发触发段错误（CI 曾报 exit code 139）。
- 测试稳定：`backend/tests/test_session_manager.py` 将 4 处 `last_activity = 0` 改为基于当前单调时钟的 `expire_idle()`，修复新开机 Linux VM 单调时钟不足 60 秒导致的空闲回收误失败，并补充 `test_close_waits_for_detached_runtime_after_fail_before_db_close` 确定性回归测试。

验证：相关测试通过，关闭竞态相关用例 10 轮连续通过。

## 2026-11-25 显式拒绝内存数据库路径

在 `backend/core/db.py` 新增 `validate_database_path`，于 `BackendSettings`、`ThreadLocalDatabase` 与 `connect_database` 入口统一拒绝 `:memory:`、空路径、`.`/`..`、目录路径以及 `file:` / `mode=memory` SQLite URI，直接抛 `ValueError`，避免静默启动后到后台工作线程才报缺表（详见 [backend/core/DECISIONS.md](../core/DECISIONS.md)）。

验证：相关测试通过，实测传 `BACKEND_DATABASE_PATH=:memory:` 在导入启动入口即被拦截，传临时 SQLite 文件路径可正常完成真实 `uvicorn` 进程启动并响应 `/healthz` 与 `/chat/sessions`。

## 2026-09-19 整篇文档阅读接口

新增 documents/full：从本会话的 documents.zip 读取选中文档目录下全部 Markdown 块，按数字路径顺序排序，保留 key 和正文以支持前端整篇阅读及引用定位。目录或块 key 均可选中文档；无归档或文档返回 404，越界路径返回 422。聚合在 document_view 中完成，不逐段发起 gRPC 请求，不混入其他文档。

先以 HTTP 回归测试复现缺少接口，再实现；backend 全量 96 项通过。真实归档中的 Orion 文档返回项目概览、时间预算和成功标准三个块，前端已验证整篇渲染和高亮。

## 2026-09-19 跨标签页会话目录

新增 GET /chat/sessions，直接调用持久化 CRUD 读取最近会话，不依赖浏览器本地缓存或已加载的 manager。limit 默认 100、限制在 1-200。先以第二个客户端重启后查询目录的测试复现 405，再增加接口；backend 全量 95 项测试通过。设计与 API 文档同步。

## 2026-09-19 前端联调：追问保留历史

真实浏览器中提交第二轮后，旧对话从页面消失；数据库内容仍在。原因是 create 的 ResumeContext.turn_ids 只包含新轮，前端用该首帧替换快照后丢失历史。现于 begin 提交后读取会话全部轮次 ID，再登记订阅并捕获当前轮副本；首帧和 resume 使用同一历史组装机制。

先增加 test_completion_snapshot_keeps_previous_turns 复现缺少第一轮，再修改 create 上下文。backend 全量 94 项测试通过；重启后浏览器提交追问时，既有答案和取消轮次均保持显示。

# Backend Devlog

last updated: 2026-09-16

## 2026-09-16

### 前端读取通道：原始文件下载与处理后 md 查看缺失

- 补齐三条读取路径（均按会话资源引用解析 bucket/key，跨会话不可达）：manager.download_file（raw-only，经注入的 ObjectStore 读回字节）、manager.list_documents（解析 documents.zip 归档成员，返回 key+size）、manager.read_document（复用 document service ReadBlocks 按整文件 key 取全文，区别于段落级 read_block）。ObjectStore 以 object_store 参数注入 manager/registry/main.create_app，未注入时按环境构造；backend 依赖新增 traceagent-shared。路由新增 GET /chat/sessions/{id}/files/{resource_id}（octet-stream + UTF-8 文件名 Content-Disposition）、GET .../documents（成员列表）、GET .../documents/content?key=...（全文）。
- TDD：FakeAgent 升级为向注入的 FakeStore 写入 raw/documents.zip 并应用 remove_raw 删除（替身镜像 document service 真实落点，读取路径的测试组成与生产一致）；manager 级 2 个测试与 ASGI 端点测试先行（旧实现 AttributeError 红）。backend 93 项通过（92+1）。

### 会话生命周期故障出口与文件业务串行化（问题 3 修复）

- fail() 从"只标损坏"改为完整退出语义：置 broken、把 runtime 引用清空并取消执行、清空缓存 active_turn_id、补发挂起 pending_cancel 的响应（{"status": "failed"}）、关闭并清空订阅，最后生成尽力收口任务（把活跃轮条件更新为 failed/storage_failure、清 session 认领；数据库仍不可用时静默交给重启收口）。close() 等待收口任务完成，消除收口写与 db.close() 的连接竞争（曾触发 sqlite 段错误）。效果：一次事务写失败不再"命令循环卡死 + manager 永不回收"，空闲期限后 reaper 可回收，重载的会话直接可用；此前除 detach 外所有命令被拒直到重启。
- upload_files/remove_file 的业务主体移入命令队列（新命令 upload/remove）：与调用方输入无关的文件形状校验留在入队前，配额检查（依赖会话当前资源状态）、document service 调用和资源替换在 _handle_upload/_handle_remove 内串行执行；_handle_replace_resources 收缩为转调新抽取的 _replace_resources 事务壳，public get_file（唯一调用者是 remove_file）并入 _handle_remove。修复并发上传的配额 TOCTOU、last-write-wins 与失败方孤儿 bundle。
- TDD：新增 test_finish_write_failure_resolves_cancel_reclaims_and_recovers（旧实现下 cancel 等待悬挂超时、close 挂起）与 test_concurrent_uploads_serialize_and_enforce_quota（旧实现下两笔并发上传都成功，last-write-wins）。backend 90 项通过（88+2），test_session_manager+test_session_files 连续 5 轮全绿（曾暴露收口任务与 teardown 竞争，由 close() 等待修复）。

### 已完成工作

- 打通引用回溯读链路：document service 新增 ReadBlocks RPC（按会话桶拉取 documents.zip 归档，按 key 精确提取段落文本，缺失 key 返回 found=false，缺桶/无归档映射 NOT_FOUND）；backend 的 DocumentResourceClient 增加 read_blocks 映射；manager.read_block 从本会话 documents 引用解析 bucket 并转发（桶按会话隔离，跨会话不可达）；新增 HTTP 端点 GET /chat/sessions/{id}/blocks?key=... 供前端回溯答案中的段落引用。proto 用 canonical 方式重新生成（-I. 输出到仓库根，agent/tests 的 packaging 测试提供生成方式权威），修复此前错误的生成方式。TDD：document service RPC 测试 3 个、client 往返测试、manager 归属测试、ASGI 端点测试先行。全仓 349 项通过（agent 203+3 skip / backend 88 / document_service+shared+storage 58）。

- 修复 8 个从未绿过的存量测试并定案资源下发契约。诊断：这 8 个测试自 26527f0（document service 拆分）提交起就是红的，从未通过，混杂三类问题：(1) resource_path 契约矛盾——4 个测试期望 bundle-only、test_delete 期望含 raw；查 agent 侧 load_workspace_payload 后定案 bundle-only（agent 只消费 documents/index），turn_runtime begin 和 resources.prepared payload 过滤 raw，test_delete 断言重写为对齐契约；(2) 测试自身陈旧——qa_crud 列集缺后来迁移的 size_bytes，upload_rejects 字节用例算术错误（2 字节永远超不了 8 的限额，改用默认 8 字节 content）；(3) 测试 bug——http_disconnect 用 create_session().__await__() 拿 coroutine wrapper 去 json 序列化，改为正常 await。另外补上此前迁移遗漏的 2 处 registry.upload_files 调用点。全量 85 项通过，首次全绿。

- SessionManager 清理：删除无调用者的 _complete_pending_cancel（旧 cancel 命令设计的残留，pending_cancel 补发实际在 broadcast 终态分支完成）；broadcast 的订阅循环从 terminal/else 两份重复合并为一份；_transaction 的广播循环改用 broadcast 复用同一发布路径。纯重构，行为不变，328 行收敛到 314 行。

- 删除 CRUD 的 commit 参数：9 个写函数只执行语句、永不自行提交，提交权统一收进 crud.transaction() 边界（单条和多条写入共用同一提交点）。services 里 11 处 commit=False 全部消失，registry 的单条 create_session 包进事务；测试种子写入按跨连接可见性包进事务块，回滚测试同步适配。原子性从约定变成结构：业务代码不再能中途提交。全量 77 项通过，失败集合与基线一致。

- 上传/删除文件业务从 registry 迁入 manager：upload_files（校验含累计限制、document service 物化、_raw_sizes、replace_resources）和 remove_file（get_file 校验、remove_raw、替换）成为 manager 方法，manager 构造参数新增 document_client；registry 删除两个业务方法和 Path/ValidationError 导入，只剩生命周期协调。routes 改为 get_or_create 后直调 manager。TDD：新增 manager 层上传校验测试（旧实现下红），调用点适配 14 处，补齐 tests/docs/test_session_files.md；全量 77 项通过，失败集合与基线一致。

- 事务壳归还 runtime：TurnRuntime 构造参数从 write 回调改为直接持有 database，_write 自带连接、BEGIN、提交与 to_thread；manager 侧 _runtime_commit 删除，换成 _refresh_state（缓存同步点）。refresh/publish/fail 三个注入回调保持纯职责，事务失败标损坏的语义并入 runtime 的 _write。写所有权与写执行权对齐：runtime 写库就自己开事务。纯重构，76 项通过，失败集合与基线一致；测试注入点适配（假 database 替代假 write，取消测试改闸 _runtime_publish）。

- 删除 SessionRegistry.complete：registry 收缩为纯 manager 生命周期协调（get_or_create/create_session/回收），不再承担业务校验和命令转发。内容和 run_options 校验（含空白 content、未知字段、正数超时）迁入 manager 的 create_completion 入口；routes 改为 get_or_create 后直调 manager.create_completion。TDD：新增 manager 层校验测试（旧实现下红），调用点适配 14 处，全量 76 项通过，失败集合与基线一致。
- 同步 SESSION_MANAGER.md、DESIGN.md 的调用链与 tests/docs。

- 建轮事务从 manager 迁入 runtime 的 begin：_handle_create 收缩为冲突检查、分配 turn_id、构造携带 content 的 runtime；begin 事务创建 turn、用户消息、置 in_progress、认领 active_turn_id，命令协程经 begun 信号等待提交后返回（堵住丢消息窗口与并发双建轮）。close 的等待条件改为 runtime 存在即等待，覆盖建轮窗口。TDD：3 个目标测试先行（begin 失败整体回滚、首帧快照携带用户消息、取消时序），全量 75 项通过，失败集合与基线一致。
- 同步 SESSION_MANAGER.md 的调用链、创建流程、所有权表与 tests/docs/test_session_manager.md。

- TurnRuntime 去除 manager 耦合：构造参数改为 session_id、agent_client 与 write/publish/fail 回调；manager 新增 _runtime_commit（事务提交+缓存刷新+失败标损坏）和 _runtime_publish（事件转发）两个注入点。runtime 不再读写 manager 状态，测试假对象从 fake Manager 变为三个 lambda 式回调。纯重构，行为不变。
- 顺带修复 test_runtime_cancel_before_first_step_cleans_up：旧用例向构造函数传入不存在的 files 参数导致 TypeError，属存量失败；新签名下修正并恢复通过（全量 74 通过 / 8 存量失败，失败集合与改前一致）。
- 同步 SESSION_MANAGER.md 的调用链、所有权与回调通道描述。

- 删除 TurnRuntime.write_lock：run() 单任务内顺序 await 每次写，锁永远无竞争；同连接事务不重叠实际由 to_thread 独占线程 + thread-local 连接保证，跨连接写竞争由 SQLite 文件锁和 busy_timeout 排队。纯重构，行为不变。
- 同步 SESSION_MANAGER.md 的串行边界与取消语义描述（write_lock 引用改为真实串行机制）。

## 2026-09-15

### 已完成工作

- document service 代码从 agent 目录迁移到独立顶层服务包；backend 的 document client 继续只依赖共享协议，不导入任一业务包。
- 将 backend 到 agent 的 gRPC 调用拆为两条连接：`DocumentResourceClient` 负责资源准备，`AgentClient` 只负责 ChatCompletion。
- 新增 `DOCUMENT_SERVICE_TARGET`、独立请求超时和消息上限；默认 document service 地址为 `127.0.0.1:8002`，agent 保持 `127.0.0.1:8001`。
- SessionRegistry 在上传/删除文件时调用 document client，TurnRuntime 只调用 agent client；资源服务故障统一映射为 `DocumentServiceError`。
- TDD：新增独立 document client 与双服务配置测试；协议、document service 入口和 backend client/config 定向测试通过。

## 2026-09-13 20:10:00

### 已完成工作

- 按 Codex（53c542d9）core/app-server 分层重构执行边界：TurnRuntime 成为自治执行体，拥有轮内全部状态（per-turn seq、工具组配对、TurnView、gRPC call），自己写 chat_messages、写轮终态、广播事件；SessionManager 收缩为 create/cancel/attach 三个命令 + detach/close 生命周期管道，只管 session 级状态和订阅。
- chat_messages 唯一键从 (session_id, sequence) 改为 (turn_id, sequence)，turn_id 变为 NOT NULL、禁止 system 角色；get_next_message_sequence 按 turn 分配；list_messages 按轮创建顺序+轮内 seq 拼接。活跃轮唯一保证同一 turn 只有一个写者，消息写入不再需要 manager 串行化。
- manager 对 runtime 的唯一反向通道是 runtime.cancel()（设标志+call.cancel()，不进队列、不打断在途写事务）；runtime 到 manager 只有 broadcast（asyncio 单线程原子）和 fail()（事务失败标记损坏）。
- cancel 语义对齐 Codex interrupt：_handle_cancel 登记 pending_cancel 等待者即返回，runtime 自己写 cancelled 终态并广播，manager 在 broadcast 终态时补发响应。
- runtime 写路径加 write_lock：cancel 可在 begin 事务在途时到达，终态事务必须等它提交，避免同一连接事务重叠；_finish 写失败标记 manager 损坏后放弃，不再让异常逃逸。
- run() 收口统一：无论 begin 前取消、流中断、异常，最终都走 _finish 写终态；不再有"启动前取消不收尾"的窗口。
- TDD：先更新测试为新结构语义（runtime 自治、per-turn seq 唯一性、取消后事件丢弃），全量 72 项通过；同步 SESSION_MANAGER.md（分层所有权表、串行边界、取消语义）与 table.md（消息唯一键）。

### 当前边界

- 消息 sequence 为轮内序号；跨轮顺序依赖 chat_turns.created_at/rowid，模型上下文按该顺序拼接。
- runtime 广播在 runtime 任务上下文执行，manager.broadcast 不再加命令队列；close 时若轮在途，先 cancel 并等 runtime 收口，再由终态广播触发关闭。
- 未配齐工具组在取消/失败时随 runtime 消亡，不落库（与上版一致的展示取舍）。

## 2026-09-13 19:05:00

### 已完成工作

- SessionManager 公开面收缩为三个业务入口：create_completion、cancel、attach；detach/close 保留为生命周期管道。start_turn/resources_prepared/agent_event/worker_ended 四个转发方法删除，TurnRuntime 作为内部调用方直接经 _ask/_tell 发送 begin/event/ended 命令。
- resources 与 start 合并为单个 begin 命令：同一事务内替换资源引用（refs 非空时）、设置 in_progress 并读取 chat_messages，少一次事务往返；resources.prepared 与 turn.started 事件在同一事务提交后按序广播。
- 纯重构，行为不变：71 项测试通过；同步 SESSION_MANAGER.md 与 table.md 中的调用链描述。

### 当前边界

- begin/event 仍走 _ask（event 需回执驱动背压，begin 需返回模型输入）；ended 走 _tell。命令总数从 8 降到 6（create/cancel/attach/detach + begin/event/ended/stop 的内部命令）。

## 2026-09-13 18:30:00

### 已完成工作

- 删除事件持久化路线：chat_events 表、crud 的 create_event/list_events/get_last_event_sequence/iter_events_through、manager 的 last_event_seq 与事件落库全部移除；过程事件只更新内存 TurnView 并广播订阅。
- chat_turns 新增 error 列：_finish 与启动收口在同一事务写入终态错误（如 backend_restarted），恢复快照直接读列，不再依赖事件 payload。
- 重写 session_history.build_snapshot：读取 chat_messages（按 sequence）与 chat_turns，按 turn 分组渲染历史轮 items（user/assistant/tool，tool 按内容区分成功与失败），附加当前轮内存副本；ResumeContext 删除 boundary、新增冻结的 turn_ids 列表。
- attach 时冻结已存在轮次 ID 列表：attach 之后新建的轮不进首帧、只经订阅送达，保持首帧与增量不重复、不遗漏；已知取舍是取消/失败轮中未配齐工具组不再展示（无消息行）。
- 广播事件字典瘦身为 {type, turn_id, payload}，routes 不再剥离 seq 字段。
- TDD：先写“纯 CRUD 构造历史即可恢复”与“error 落库”两个失败测试，实现后全量 71 项测试通过；同步 DESIGN.md、SESSION_MANAGER.md、table.md、API.md 与 tests/docs 三个测试说明。

### 当前边界

- 页面恢复不再重放事件：历史展示保真度以 chat_messages 为准，取消/失败轮的半截 assistant 文本、interrupted 工具与 retry 过程项不再出现在恢复快照中。
- 快照预算只检查最终序列化大小；历史读取改为一次加载会话全部消息，不再逐条流式读取。
- 前端尚未迁移，快照与增量字段格式（增量无 session_id/seq）可随后续前端工作调整。

## 2026-09-13 17:14:14

### 已完成工作

- 为 SessionManager 引入 Command(name, args, reply) 数据结构，commands 队列不再传三元组；reply 只承载命令回执，允许为 None。
- 新增 _tell：resources/ended 这类不需要返回值的 runtime 通知只入队不建 Future；_ask 保留 reply 语义、同步守卫和内部命令背压，外部命令 put_nowait 满队列报繁忙。
- _run 改为消费 Command 对象，异常仍通过 reply 回传；调用方已取消时统一回收 handler 产生的 ResumeContext 订阅。create/attach 继续返回 ResumeContext，Runtime producer 生命周期不变。
- TDD：全量 backend 72 项测试通过；同步 SESSION_MANAGER.md。

### 当前边界

- 对外 ResumeContext/SSE 语义与上一版一致；仅内部命令表示从三元组改为 Command，resources/ended 改走 _tell。

## 2026-09-13 17:08:05

### 已完成工作

- 简化 SessionManager._ask：删除 asyncio.shield、CancelledError 清理回调和 done_callback，改为裸 await 命令回执；调用方取消不撤销已入队命令，handler 产生的无人接收订阅由唯一消费者 _run 统一回收。
- 新增 _ask 同步守卫：handler 已 set_result 但调用方恢复前被取消时，同步关闭并摘除 ResumeContext 的订阅，避免该窄窗口泄漏。保留内部命令 await put 的背压等待，外部命令 put_nowait 满队列报繁忙。
- TDD：先补 5 项并发测试（排队中取消、handler 执行中取消、create 失败、cancel/event FIFO、set_result 后取消），重构后 backend 全量 72 项测试通过；同步 SESSION_MANAGER.md 与对应测试说明。

### 当前边界

- 对外 ResumeContext/SSE 语义不变；取消清理只发生在 _run 与 _ask 守卫，不依赖跨任务回调。

## 2026-09-13 15:38:02

### 已完成工作

- 重构 SessionRegistry：删除 loading 共享 Task、get_or_load 和 creation_lock，改为每 session 的 Entry 状态机（CREATING/READY/CLOSING）；全局锁只保护 entries 查询与状态转换，加载、关闭、create_completion 全部在锁外执行。
- complete 与 cold resume 共用 get_or_create：不存在时当前请求取得创建权，CREATING 期间其他请求立即 409，不等待不共享；创建失败或被取消时 abort 创建权并关闭未注册 manager。cancel 改用纯获取的 get，空闲已回收会话返回 404。
- evict_idle 与 close 改为锁内 READY→CLOSING、锁外关闭后移除 entry；Route 的 resume/cancel 接入新 API。
- TDD：先更新测试为红（管理权中断回滚、CLOSING 冲突、Registry.get NotFound），实现后 backend 全量 67 项测试通过；同步 DESIGN.md、SESSION_MANAGER.md、API.md 与对应测试说明。

### 当前边界

- 提交仍不做去重；cancel 不再冷加载已被回收的空闲会话。单 backend worker 仍是 Manager 唯一所有权的部署前提。

## 2026-09-12 23:34:55

### 已完成工作

- 将 service 中的恢复查询、消息序号查询、资源删除和历史事件读取 SQL 下沉到 CRUD；历史事件仍逐条读取，资源替换仍在同一事务中完成。
- 将 transaction() 从 core/db.py 移到 crud/crud.py，统一负责事务开始、提交和回滚；service 使用 crud.transaction 组合数据操作。
- 新增 service 不直接执行 SQL 的边界检查，并调整事务回滚测试入口；目标测试先失败后通过，backend 全量 66 项测试通过，设计和对应测试文档同步。

## 2026-09-12 23:29:25

### 已完成工作

- 删除 Registry 在 complete、get_or_load 和加载完成时的服务关闭拒绝分支，以及对应 closed 字段；保留应用退出时的资源清理和 manager、订阅生命周期状态。
- 新增清理后重新加载会话的测试，先因服务关闭检查失败，删除后通过；backend 全量 65 项测试通过，设计与测试说明同步。

## 2026-09-12 23:21:24

### 已完成工作

- 删除 completion 的 request_id 字段、请求指纹计算和提交去重分支，turn.created 不再写去重元数据。每次 POST 按新提交处理，同一会话仍由 manager 限制一个活跃轮次。
- 同步 API、设计、表说明及对应测试文档；验证已删除字段被拒绝、相同问题独立提交创建不同会话，backend 全量 64 项测试通过。

### 当前边界

- 拿到 session_id 后断线使用 resume；首帧前未拿到会话 ID 时重新提交可能产生独立会话。

## 2026-09-12 23:13:01

### 已完成工作

- 删除 Registry.complete 的独立受理任务、shield 和配套清理集合，将 _complete 合并进 complete；请求协程直接执行校验、去重和创建逻辑。
- 调整取消测试：显式取消等待创建锁的请求会中断受理，不创建轮次；同步设计及对应测试文档，backend 全量 64 项测试通过。

### 当前边界

- TurnRuntime 仍独立执行，SSE 断开只解除订阅；请求协程显式取消时，不再保证整个受理过程继续完成。

## 2026-09-12 22:41:37

### 已完成工作

- 接入 SessionRegistry、每会话 SessionManager 和独立 TurnRuntime，通过现有 gRPC 协议准备资源、执行和取消；创建、取消、事件入库经同一串行入口，完整工具消息组原子提交。
- API 收敛为 POST /chat/completion、GET /resume、POST /cancel。页面断开仅解除订阅；恢复按数据库历史与当前轮快照生成首帧，再接实时增量，无客户端游标。
- 实现请求幂等、慢订阅隔离、空闲回收及重启遗留轮次收口；修复首帧前断开导致重复创建、协程启动前取消漏收尾和订阅等待取消丢事件的问题。
- 按 TDD 验证行为，backend 全量 64 项测试通过；包含真实 gRPC、有效 DOCX 样本、SQLite 回滚和 ASGI 断开场景。设计、API、表说明及对应测试文档已同步。

### 当前边界与下一步

- 当前使用单 backend worker；进程重启将未完成轮次标为 failed，不自动重新执行 agent。
- frontend 尚需从旧 /qa/tasks 接入新接口；尚无租户鉴权和历史分页。

## 2026-09-12 21:35:35

### 已完成工作

- schema/CRUD 统一为 `chat_sessions/chat_resources/chat_turns/chat_messages/chat_events`，关联字段改为 `session_id`；会话 CRUD 函数、外键和索引同步改名，原有约束与读写逻辑保持不变。
- 同步表设计、DESIGN.md 及三个测试文件对应的 tests/docs 说明；旧库沿用重建策略，不迁移数据。
- TDD：新命名测试先因缺表和缺会话函数失败，实现后 CRUD/消息约束 34 项通过；全量 backend 测试 44 通过、10 失败，差异检查通过。

### 当前问题与下一步

- service/routes 尚未迁移。相同的 10 项业务测试在修改前因 `create_task` 不接受 `metadata` 失败，本次改名后因仍调用旧 `create_task` 失败；后续需接入新会话 CRUD。


## 2026-09-10 15:15:29

### 已完成工作

- 按“只对齐 core”范围：config.py 将 agent 地址从 HTTP `agent_service_base_url` 改为 gRPC 目标 `agent_service_target`（默认 `127.0.0.1:8001`，env `AGENT_SERVICE_TARGET`），同步 `main.py`、`scripts/start.sh`、README。
- db.py 移除 legacy 表清理与 `qa_tasks.memory_json` 迁移，`initialize_database` 只按 `SCHEMA_SQL` 建当前 QA 表；旧库改为直接重建。
- 删除 core/storage.py，移除 `task_service.py` 中的 `compute_sha256` 引用。
- TDD：test_config.py 先红（缺 `agent_service_target`、旧表仍被删），实现后 test_config/test_qa_crud/test_agent_client/test_message_schema 共 43 passed；test_qa_task_flow.py 10 项仍因 service 未迁移失败（与基线一致）。
- 同步 DESIGN.md 与 tests/docs/test_config.md。

### 下一步

- service/routes/agent_client 迁移到 gRPC + resource_refs 及新 crud/schema。

## 2026-09-08 19:27:49

### 已完成工作

- 仅落地 qa_messages 表：消息序号、组内位置和调用 ID 唯一约束，角色/工具字段/JSON 数组校验，以及 task/turn 归属复合外键。
- 按确认范围不接 CRUD/service；整组配对写入、取消与新轮交接、稳定历史读取及旧版消息表迁移仍待实施。同步表设计与设计入口。
- TDD：17 项新测试先因缺表失败，实现后全部通过；覆盖重复初始化、非法数据、跨 task 关联和整组事务回滚。
- 全量 backend 测试 24 passed、12 failed；修改前基线为 7 passed、12 failed，失败项一致，涉及原 schema/业务不一致及路由测试兼容性，本轮不修复。

## 2026-09-08 19:18:17

### 已完成工作

- 确定同一 task 共用锁的轮次交接：旧轮最后合法写入提交 → 本地取消事务提交 → 新轮保存用户消息并读取稳定历史快照 → 锁外生成。
- 旧 worker 的事件及收尾按自身 turn_id 条件处理，不补写历史、不清除新 active_turn；组序号分配与消息插入处于同一事务。
- 同步 DESIGN.md 与 table.md，统一替换 turn 级锁表述。仅文档设计，待实现；git diff --check 通过，未运行行为测试。

## 2026-09-08 19:11:06

### 已完成工作

- 确定 qa_messages 稳定历史表设计：普通完整消息单独提交，带工具调用的 assistant 与全部实际工具结果按 tool_call_id 配齐后原子入库。
- 取消允许当前事件临界区结束，之后丢弃未配齐组及迟到事件；下一轮仅从 qa_messages 重建上下文，qa_events 保留过程展示用途。
- 同步 table.md 和 DESIGN.md；本轮仅文档设计，尚未修改 schema 或业务实现。git diff --check 通过，未运行行为测试。

## 2026-05-23 03:47:46

### 已完成工作

- backend 破坏式重构为 QA-only 服务，状态事实来源改为 `qa_tasks / qa_documents / qa_messages / qa_turns / qa_events`。
- 旧 `/tasks`、`result/trace/replay/audit`、字段抽取 schema、字段提交和审计相关 CRUD/service 已下线。
- 新增 `/qa/tasks`、`/qa/tasks/{task_id}/inputs`、`/qa/tasks/{task_id}/events` 和 `/qa/tasks/{task_id}/cancel` API。
- `AgentClient` 改为调用 document QA chat completions 和 completion cancel，不再调用旧 file extraction stream。
- 同步更新 backend README、API/DESIGN 文档和 QA-only 测试说明。

### 验证

- `PYTHONPATH=. pytest backend/tests -q`，结果 `8 passed`。
- `cd agent && conda run -n agent-gate python -m pytest tests -q`，结果 `91 passed`。

## 2026-05-20 20:43:54

### 已完成工作

- `GET /tasks/{task_id}/replay` 的 `actions` 现在优先从 `trace.events` 生成，把非空 `model_message` 和 `tool_completed/tool_failed` 保留在同一条时间线里。
- 旧 trace 没有 `events` 时继续回退到 `trace.actions`，并保留剥掉旧 tool 顶层 `reason` 的兼容行为。
- 补充 backend replay 时间线回归测试和前端终态 replay 顺序回归测试，保证连续 tool group 仍折叠在原始位置，不集中挪到文字上方。

### 验证

- `PYTHONPATH=. uv run --project backend pytest backend/tests/test_task_flow.py`，结果 `14 passed`。
- `npm test -- --runInBand frontend/tests/task-detail.test.tsx`，结果 `37 passed`。

## 2026-05-18 18:37:31

### 已完成工作

- 新增 `task_events` 持久化事件表和 CRUD，任务内用递增 `sequence` 作为回放和续传游标。
- `POST /tasks`、`GET /tasks` 和 `GET /tasks/{task_id}` 现在返回 `stream.state` 与 `stream.last_event_seq`。
- 新增 `GET /tasks/{task_id}/events?after_seq=n`，以 SSE 返回 `seq > n` 的事件；任务未结束时会等待新事件，终态后关闭。
- 同步更新 API/设计文档，并新增 `backend/tests/test_task_events.py` 与一一对应测试说明文档。

### 当前进展

- 后端已经具备第一阶段 `snapshot + events` 流式基础能力；agent 抽取仍可先走现有非流式调用，再把关键阶段归一成任务事件。

### 验证

- `PYTHONPATH=. pytest backend/tests -q`，结果 `22 passed`。

## 2026-05-05 01:05:20

### 已完成工作

- `table_audit` 没有现成 summary 时，backend 会从行列数、空白列分布和结构信号生成简短摘要。

### 当前进展

- 前端 replay 字段卡可使用 `query_audit.summary` 展示“查表摘要”，再用 `set_field.reason` 展示“模型判断”。

### 验证

- `python -m pytest backend/tests/test_task_flow.py -q`，结果 `15 passed`。
- `npm test -- task-detail.test.tsx --runInBand`，结果 `19 passed`。
- `npm run lint`，通过。

## 2026-05-04 22:37:01

### 已完成工作


### 当前进展


### 验证

- `python -m pytest backend/tests/test_task_flow.py -q`，结果 `12 passed`。

## 2026-05-04 02:20:00

### 已完成工作

- 增加任务 replay 数据流：`GET /tasks/{task_id}/replay` 返回 documents、`display_html`、`outline_tree`、broad plan、actions、field states 和最终 result。
- backend 从 `agent_stage_runs` 中复用 document_processor 的 `display_html` 和 file_extraction_agent 的 trace，不重新解析 PDF 或重跑模型。
- route/replay validator 保留：最终 result 仍由 `set_field` actions reduce 得出，并校验证据 id 能在 document index 中定位。
- 后端超时配置支持长 PDF OCR/抽取场景，前端代理也允许更大的上传 body。

### 当前进展

- 真实任务 `task_fc1c4d34a48742c9b7785f13f497ced8` 虽然最终状态为 `failed`，但 replay endpoint 已返回 `52` 个 actions、约 31 万字符 `display_html` 和完整字段结果。

### 验证

- `PYTHONPATH=. python -m pytest backend/tests/test_task_flow.py -q`
- `curl http://127.0.0.1:3010/api/backend/tasks/task_fc1c4d34a48742c9b7785f13f497ced8/replay` 验证 replay payload 包含 actions/display_html/outline_tree/result。

### 遇到的问题

- 旧详情页在 failed task 上会隐藏 replay，实际不利于查看已经成功的 extraction 输出，已改为只要有 trace/result 就尝试拉取 replay。

### 下一步


## 2026-04-30 20:42:20

### 已完成工作

- broad 阶段过程摘要会记录统一 `search_grep` 查询词、候选写入数量、`copy_field_candidates` 数量和 `finish_broad` 原因。
- resolution 阶段过程摘要会记录二次 `search_grep` 查询词、`add_resolution_candidate` 数量、`count_field_candidates` 统计结果和 `final_decision` 是否执行。
- 前端 trace 详情修复 action refs 渲染 key：用户界面仍只展示 document/page/span，不暴露 block_id，但 React key 会包含 block_id/index，避免同页同 span 的不同表格行触发重复 key warning。

### 当前进展


### 验证

- `conda run -n agent-gate python -m pytest backend/tests/test_task_flow.py -q`，结果 `10 passed`。
- `pnpm test -- task-detail.test.tsx --runInBand`，结果 `7 passed`。

### 遇到的问题

- 前端 dev server 在真实长表格 trace 中提示 duplicate key，原因是 action refs 可能具有相同 document/page/span；已改为仅渲染 key 使用 block_id/index，展示文本不变。

## 2026-04-29 22:52:10

### 已完成工作

- 后台 pipeline 失败时会把任务写成 `failed / done`，并通过 `GET /tasks/{task_id}` summary 的 `error_message` 暴露失败原因。
- 前端上传工作台不再预置 `task_type` 或业务字段；`task_spec` 默认只有空 `task_name` 和空 `fields`。
- 任务创建后右侧最近任务立即新增“处理中”记录，最新创建的任务固定显示在最上方；后续轮询只更新原位置的状态，完成后显示“处理结果”和 route / 失败状态。
- 同步更新 `backend/docs/API.md`、`backend/docs/DESIGN.md`、`frontend/docs/DESIGN.md` 和对应测试说明文档。

### 验证

- `PYTHONPATH=. pytest backend/tests -q`
- `pnpm test`
- `pnpm lint`

## 2026-04-29 20:32:22

### 已完成工作

- 同步根 `README.md`，将项目总览从早期服务拆分说明更新为当前MVP 闭环。
- 在 `backend/docs/DESIGN.md` 中补充 route 术语映射：`accept -> pass`、`review -> human_review`、`reject -> reject`，并说明第一版 MVP 暂不单独实现 `fallback`。

### 验证

- 本次只更新文档，不涉及运行时代码或测试文件。

## 2026-04-29 20:22:12

### 已完成工作

- 将前端复核页的字段证据文本改为默认收起的可折叠区域，标题显示 `证据文本（N）`，展开后继续按受控 markdown 渲染证据表格和正文。
- 保持 trace 页证据展示方式不变，只收敛 waiting_review 复核区的长证据文本占屏问题。
- 同步更新 `frontend/docs/DESIGN.md` 和 `frontend/tests/docs/task-detail.test.md`，说明复核证据折叠交互。

### 验证

- `pnpm test`
- `pnpm lint`
- `pnpm build`

## 2026-04-29 20:10:55

### 已完成工作

- `field_resolution` 现在展示 route 前 agent 输出字段、读取的相关字段和实际执行的 action，避免把 extraction 定案和 route validation 混在一起。
- 前端任务详情页同步展示 `Agent 输出字段（route 前）` 和 `Route 结论`，候选 blocks 继续以可折叠 markdown 正文展示且不暴露 block id。

### 验证

- `python -m pytest backend/tests -q`
- `pnpm test`
- `pnpm lint`
- `pnpm build`

## 2026-04-29 18:45:33

### 已完成工作

- 扩展字段级 `agent_process`，新增 `process_steps`，按 `broad_extraction -> field_resolution -> final_result` 展示 broad 候选证据、resolution/tool 动作和最终结果。
- 让 `GET /trace`、review handoff 和 audit 中的字段决策过程复用同一套 `process_steps` 派生逻辑，不新增数据库表结构。
- 前端任务详情页在 trace、review 和 audit 中展示三段式 agent 过程，并保留原有证据 markdown 渲染。

### 验证

- `python -m pytest backend/tests -q`
- `pnpm test`
- `pnpm build`
- 临时 `8004/3002` 浏览器全流程验证：上传 DOCX、查看结果/证据/审计、人工复核 handoff 与提交后 audit。

## 2026-04-29 18:06:03

### 已完成工作

- 扩展 trace / review / audit 响应中的 `agent_process`，让前端能展示 file extraction 字段决策过程、证据、跨字段参考、global lookup 和 validation action。
- 新增 `frontend` Next.js + Tailwind + shadcn/ui 工作台，支持多文件上传、外部 `task_spec`、Markdown 证据渲染、人工复核、trace 和 audit 展示。
- 修复 review 后状态展示：任务完成后 `GET /tasks/{task_id}` 返回 `completed / done / needs_review=false`，前端刷新详情时同步更新最近任务缓存。

### 当前进展

- 已分开提交 backend 与 frontend 改动：`8375837 feat(backend): persist agent trace process`、`64a3dba feat(frontend): add Next.js workbench`。
- 当前本地服务使用 frontend `3000`、agent service `8002`、backend `8003`；前端代理已连到 backend。

### 遇到的问题

- 历史任务在新增 `agent_stage_runs` 之前创建，因此旧任务的 `agent_trace` 为空；新任务才会持久化完整 agent 调用记录。
- 复核完成后历史 route 仍可能是 `review`，所以 summary 的 `needs_review` 不能再从历史 `field_routes.needs_review` 推断，已改为只看当前任务状态。

### 验证

- `PYTHONPATH=. pytest backend/tests -q`
- `pnpm test`
- `pnpm lint`
- `pnpm build`

## 2026-04-28 16:09:24

### 已完成工作

- 移除 `backend` 内置 task spec，不再在 `core/config.py` 写死 `civilized_dormitory` 字段 schema。
- 调整 `POST /tasks`：调用方必须在 multipart 表单中显式传入 `task_spec` JSON，缺失时返回 `422`。
- 调整 `GET /capabilities`：不再暴露内置 `task_types`，改为通过 `features.external_task_spec=true` 声明由调用方提供 schema。
- 新增 `backend/tests/test_config.py` 及对应测试说明，验证配置层没有 `task_specs` 或 `task_specs_dir` 兜底。

### 当前进展

- 后端测试已通过：`PYTHONPATH=. pytest backend/tests -q`，共 6 个测试。
- `backend` 只负责接收和透传外部 task spec，不再决定业务字段定义。

### 下一步

- 在前端或实验脚本侧维护具体业务 task spec，并随 `POST /tasks` 一起提交。

## 2026-04-28 15:52:52

### 已完成工作

- 按当前设计实现 `backend` 第一版 FastAPI 服务，包含任务创建、状态查询、result、trace、review、audit 和 capabilities API。
- 新增 `backend/tests/test_task_flow.py` 及对应测试说明，覆盖 accept 自动提交、review 人工修正、文件类型校验和 capabilities。
- 同步更新 `README.md`、`docs/API.md` 和 `docs/DESIGN.md`，明确第一版是同步处理模型，且上传原始文件不持久化。

### 当前进展

- 单元级后端测试已通过：`PYTHONPATH=. pytest backend/tests -q`。
- E2E 中确认 trace 链路贯通：agent trace 会拆入 `field_traces`，review handoff 使用证据文本和 refs，audit 保存最终提交对应的 evidence refs。

### 遇到的问题

- 这不是 trace 断裂，而是字段类型契约需要收口：要么把字段定义改成列表型，要么让 extraction 输出稳定归一化为字符串。

### 下一步

- 固化真实 agent HTTP E2E 测试脚本，避免只依赖手工 curl 验证。

## 2026-04-28 10:56:45

### 已完成工作

- 修正后端文档存储边界：上传文件只作为调用 `document_processor` 的临时输入，数据库不保存原始文件、不保存 BLOB，只保存 markdown、md_list、blocks 和处理元信息。
- 统一 route 类型为 `accept / review / reject`，并同步更新 API 示例、capabilities 和 DESIGN 中的字段 route 说明。

### 当前进展

- `backend` 仍只负责任务、SQLite 记录、状态流转、人工审核、最终结果和 audit。
- LLM 相关 route 判断移到 agent service，backend 只保存 route 输出并驱动 review / audit。

### 下一步

- 按当前文档口径设计 `documents` 表，只保存标准化文本结果和处理元信息。

## 2026-04-28 10:37:12

### 已完成工作

- 新增后端 API 设计文档，固定任务、结果、trace、review、audit 和 capabilities 接口。
- 新增后端 DESIGN 设计文档，明确 FastAPI、SQLite、agent HTTP 调用和数据库表设计。
- 补充 CRUD 分层设计，采用按业务聚合拆分，而不是每张表一个 CRUD 文件。

### 当前进展

- `backend` 处于设计文档阶段，API 边界、架构边界和数据库字段已经明确。

### 下一步

- 搭建 FastAPI 项目骨架。
- 按 TDD 实现 models、crud、services 和 routes。
