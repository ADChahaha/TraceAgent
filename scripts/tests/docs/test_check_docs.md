# 文档门禁脚本测试

验证 [scripts/check_docs.py](../../check_docs.py) 对仓库公开知识文档的完整性校验：

- `test_clean_repo_passes_and_ignores_local_directories`：验证贡献指南可独立通过检查，忽略本地目录中的额外决策文件。
- `test_detects_all_doc_violations_and_exits_nonzero`：注入缺失必需文件、坏链、缺失中文锚点、超行数预算、禁用破折号/弯引号、未挂总目的模块 `DECISIONS.md` 以及未标注去向的归档 `Decision Log`，验证全部检出且 CLI 返回退出码 1。
- `test_real_repository_docs_pass_audit`：对当前真实仓库执行 `python3 scripts/check_docs.py`，锁定所有门禁项全部清零。

运行：`conda run -n agent-gate python -m pytest scripts/tests/test_check_docs.py -q`。
