# 会话列表、问答提交、取消与边界

返回 [Backend API](../API.md)。

## `GET /chat/sessions?limit=100`

- 从数据库按 `updated_at`、`created_at` 与插入顺序倒序返回最近会话：
  `{"sessions":[{"id":"...","title":"...","status":"ready","active_turn_id":null,"created_at":"...","updated_at":"..."}]}`
- `title` 优先返回持久化的模型总结标题；未落库的旧会话或未提问会话由接口按首条用户问题、首个文件名或 `Untitled workspace` 自动派生，绝不返回 UUID。
- `limit` 默认 100，允许 1-200，越界返回 422。不依赖浏览器缓存，也不加载会话执行器；打开具体会话使用 `/resume`。

## `POST /chat/sessions` 与文件管理

- `POST /chat/sessions` 创建空会话（`status="ready"`），返回 `{"session_id":"..."}`。
- `POST /chat/sessions/{session_id}/files` 接收 `multipart/form-data`（可重复字段 `file`/`files`，支持 PDF/DOCX，默认累计上限 20 个文件、总计 32 MiB），由 `SessionManager` 串行队列内校验累计配额并调用 `DocumentResourceService.PrepareResources`，成功后原子替换会话资源引用并返回 `{"resources":[...]}`。
- `DELETE /chat/sessions/{session_id}/files/{resource_id}` 仅允许删除 `raw` 类型原始文件，调用 `PrepareResources` 裁剪归档与向量后返回 `{"resource_id":"...","resources":[...]}`。上传或删除失败不修改现有资源，会话仍可继续重试。

## `POST /chat/completion`

JSON 请求示例：

```json
{"content":"总结文档","session_id":"已有会话 ID","run_options":{"tool_execution_timeout":120}}
```

- 仅接收 `application/json`（`content`、`session_id` 均必填且不可为空白，不允许额外字段）；需先由 `POST /chat/sessions` 创建会话，缺失 `session_id` 或传 `files` 返回 422，会话不存在返回 404，同一 session 有活跃轮时返回 409。
- `run_options` 当前仅支持正的有限数 `tool_execution_timeout`；每次 POST 按新轮次提交处理，拿到流后断线改用 `GET /resume` 恢复。
- 返回 `text/event-stream`，首帧快照含 `session_id`、`state.active_turn_id`、`state.title`、`state.resources` 与 `state.turns`。

## `POST /cancel`

请求与响应示例：

```json
{"session_id":"s1","turn_id":"t1"}
```

```json
{"session_id":"s1","turn_id":"t1","status":"cancelled"}
```

- 登记挂起取消并触发原 gRPC `call.cancel()`，由 `TurnRuntime` 条件提交终态并清 `active_turn_id` 后补发响应；`turn_id` 必填以防旧页面取消新轮。
- 已终结 turn 返回原终态（幂等）；`turn_id` 不存在返回 404，非当前活跃轮返回 409。
- 只操作已加载会话；会话缺失或空闲已回收返回 404，不触发冷加载。

## 失败边界与辅助端点

- SSE 建立前输入错误、会话缺失、活跃轮冲突返回 HTTP 错误；上传总内容超限返回 413。执行开始后的 agent 错误经 `turn.failed` 呈现。
- 数据库事务失败停止对应 manager 并断开订阅；历史读取失败或快照超预算（默认 32 MiB，尚无分页）不发送残缺快照。
- backend 重启后遗留轮次标为 `failed`/`backend_restarted`，`resume` 不自动重做工具。
- 保留 `GET /healthz` 与 `GET /capabilities`；旧 `/qa/tasks` 已移除。当前单进程、单用户运行，无租户鉴权；agent 与 document service 可独立或跨主机部署。
