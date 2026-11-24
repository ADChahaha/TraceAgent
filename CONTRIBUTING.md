# 贡献指南

使用 Conda 环境 `agent-gate` 和 Python 3.11。安装、启动与分包测试命令见[本地开发与测试](docs/references/local-dev-and-testing.md)。

## 了解项目

- 从[架构](ARCHITECTURE.md)和[产品规格](docs/product-specs/index.md)了解服务边界与对外行为。
- 修改前查阅[设计总目](docs/design-docs/index.md)、[工程原则](docs/design-docs/core-beliefs.md)、目标包的 `docs/DESIGN.md` 与模块的 `DECISIONS.md`。
- 跨模块任务在 `docs/exec-plans/active/` 记录目标、边界和验证方法。完成后将长期决策迁入模块文档，再将计划归档到 `completed/`。遗留问题记入[技术债台账](docs/exec-plans/tech-debt-tracker.md)。

## 提交变更

1. 写清预期行为与边界，优先用回归测试或集成测试验证。保持改动聚焦，避免修改无关文件。
2. 接口或流程变化时，同步更新设计、变更记录和 `tests/docs/`。模块决策写明选择、原因与排除的方案，并在包设计和设计总目中登记。
3. 在仓库根目录运行相关测试和以下检查。提交前检查暂存差异，排除本地配置、真实业务数据和临时产物。

```sh
python scripts/check_docs.py
python -m pytest scripts/tests -q
```
