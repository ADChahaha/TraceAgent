# Backend 流程与竞态时序

返回 [Backend 设计](DESIGN.md)。

## 会话创建与文件准备

```mermaid
flowchart TD
    A["POST /chat/sessions"] --> B["SessionRegistry.create_session"]
    B --> C["crud.transaction 写入 chat_sessions (status=ready)"]
    C --> D["返回 session_id"]
    E["POST /chat/sessions/{id}/files 或 DELETE .../files/{rid}"] --> F["入口校验格式与文件类型"]
    F --> G["SessionManager 命令队列 (upload / remove)"]
    G --> H["队列内校验累计文件数与字节配额"]
    H --> I["DocumentResourceService.PrepareResources"]
    I --> J["crud.transaction 替换 chat_resources 并广播 resources.prepared"]
```

## `POST /chat/completion` 建轮与流式落库

```mermaid
flowchart TD
    A["POST /chat/completion (JSON: session_id, content)"] --> B["校验内容与 run_options"]
    B --> C["SessionRegistry.get_or_create 取得唯一 manager"]
    C --> D["SessionManager._handle_create 检查无活跃轮并启动 TurnRuntime"]
    D --> E["begin 事务: 建 turn、写 user 消息、设 active_turn_id 与 status=running"]
    E --> F["返回首帧 session.snapshot 并消费 Subscription"]
    E --> G["后台 TurnRuntime 调用 AgentService.ChatCompletion"]
    G --> H{"事件类型"}
    H -- "delta / started" --> I["更新内存 TurnView 并广播 SSE"]
    H -- "model_message.done (无工具)" --> J["单条 assistant 入库并广播"]
    H -- "有 tool_calls" --> K["暂存待配对组，配齐全部 tool 结果后同事务落库"]
    H -- "终态 / 异常 / 取消" --> L["_finish 条件更新 chat_turns 与清 active_turn_id"]
```

## `POST /cancel` 正常取消时序

```mermaid
sequenceDiagram
    participant U as Client
    participant R as Route/Registry
    participant M as SessionManager
    participant T as TurnRuntime
    participant A as AgentService

    U->>R: POST /cancel (session_id, turn_id)
    R->>M: Registry.get 取现有 READY manager
    M->>M: 校验 turn_id 等于 active_turn_id，登记 pending_cancel
    M->>T: runtime.cancel() 设 cancel_requested 并调 call.cancel()
    T->>A: gRPC 取消传播，断开执行流
    T->>T: _finish("cancelled") 条件写终态并清空 active_turn_id
    T->>M: 广播 turn.cancelled
    M-->>U: 补发 {"status": "cancelled"}
```

## 取消与自然完成并发竞态

```mermaid
sequenceDiagram
    participant U as Client
    participant M as SessionManager
    participant T as TurnRuntime
    participant DB as SQLite

    T->>T: 收到 completion.completed，进入 _finish("completed")
    U->>M: POST /cancel (session_id, turn_id)
    M->>T: runtime.cancel() 设 cancel_requested=True
    T->>DB: update_turn_status_if_current(status in queued/in_progress/cancelling -> completed)
    DB-->>T: 条件 UPDATE 成功提交 completed 并清 active_turn_id
    T->>M: 广播 turn.completed
    M-->>U: pending_cancel 收到终态回包 {"status": "completed"}
    Note over T,DB: 若先执行 _finish("cancelled")，后续 completion.completed 或迟到事件被 cancel_requested 丢弃
```
