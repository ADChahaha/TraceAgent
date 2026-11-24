# scripts 关键决策

归属 [本地开发、测试与环境参考](../../docs/references/local-dev-and-testing.md) 与 [设计文档总目](../../docs/design-docs/index.md)，记录本地安装与多服务启停脚本的长期取舍。

## 1. 拆分为无配置的 `install.sh` 与读取 `config.toml` 的生产模式 `start.sh`，取消带 `--reload` 的 `dev.sh`

- 决定：取消带 `--reload` 的开发启动脚本，拆分为只负责安装依赖与构建前端的 [install.sh](../install.sh)（不读取配置文件）和读取根目录 `config.toml`（支持 `CONFIG_FILE` / `TRACEAGENT_CONFIG` 覆写）、经 `python -m traceagent_shared.config --shell-exports` 导出环境变量并以生产模式启动全部服务的 [start.sh](../start.sh)（不带 `--reload`，子进程使用 `exec` 并在退出清理前解除信号 trap）；未配置非空 `storage.endpoint_url`（或 `S3_ENDPOINT_URL`）时自动先启动本地 `storage` 并向其余服务导出同一地址，已配置时直接复用外部 S3 服务。
- 原因：分离无状态安装构建与有状态运行配置，避免 uvicorn `--reload` watcher 高 CPU 放大请求卡顿，同时让本地一键启动与 CI `deployment-smoke` 复用完全相同的脚本。
- 排除：保留单脚本混杂依赖安装与热重载开发启动；或在未配置外部 S3 时要求用户另开终端手工启动本地对象存储。

## 2. 以贡献指南为公开开发入口

- 决定：以 [贡献指南](../../CONTRIBUTING.md) 为开发入口，由 [check_docs.py](../check_docs.py) 校验文件、链接、模块决策与归档记录。
- 原因：贡献者在干净检出后即可运行与持续集成相同的检查。
- 排除：依赖开发者的本机配置或取消文档检查。
