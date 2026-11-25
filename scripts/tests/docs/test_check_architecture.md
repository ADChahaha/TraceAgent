# 架构与文件行数门禁测试

验证 [scripts/check_architecture.py](../../check_architecture.py) 及 `scripts/arch_lint/` 对全仓代码边界的机械校验：

- `test_file_line_limit_flags_over_300_and_only_exempts_generated_pb2`：校验超过 300 行的手写 Python 与 CSS 文件被检出并附带拆分建议，仅豁免自动生成的 `*_pb2.py`/`*_pb2_grpc.py` 及 `node_modules` 等忽略目录。
- `test_package_layer_and_backend_dip_rules_catch_absolute_and_relative_imports`：校验顶层 7 包单向分层、禁止 `backend/routes` 跳过 `services` 直连 `crud`/`db`、禁止 `backend/crud` 反向导入 `services`、禁止业务服务直接导入具体 gRPC/S3 实现，并允许装配根 `backend/main.py` 绑定具体实现。
- `test_agent_and_document_service_dip_and_internal_layer_rules`：校验 `agent` 纯核心层与 `document_service` 资源/路由层的包内分层与依赖倒置边界，允许 `document_service/main.py` 装配具体 S3 实现。
- `test_frontend_layer_cycle_dotted_names_side_effects_and_accurate_lines`：校验前端 `session-types -> lib -> ui -> components -> app` 单向分层、禁止跨服务端口越界、禁止模块循环依赖，并验证精确行号与字符串字面量不误报。
- `test_real_repository_passes_architecture_and_line_limits`：对真实仓库执行 `python3 scripts/check_architecture.py`，锁定退出码 0 且 0 违规。

运行：`conda run -n agent-gate python -m pytest scripts/tests/test_check_architecture.py -q`。
