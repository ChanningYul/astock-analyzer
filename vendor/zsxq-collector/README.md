# zsxq-collector (quantaly)

> **状态：归档 / Archived** — 本目录为 quantaly 项目的 Go 源码快照，已停止维护。
>
> 原项目地址：https://github.com/ChanningYul/quantaly
> 原作者：ChanningYul

## 背景

`quantaly` 是知识星球数据采集器（Go 语言），由 ChanningYul 开发维护。它通过知识星球 API 爬取指定星球的话题数据，存入 SQLite 数据库。

`astock-analyzer` 的 `storage/database.py` 依赖 `quantaly.db` 的数据库 schema（表结构、字段定义均来自 quantaly）。将其源码归档于此，确保两个项目版本同步、可追溯。

## 目录结构

```
zsxq-collector/          # quantaly v1.0+ 源码快照
├── collector/           # 话题采集逻辑
├── config/               # 配置读取
├── quantaly/             # 知识星球 API 封装
├── store/                # SQLite 存储层（被 astock-analyzer 直接复用）
├── go.mod / go.sum       # Go 模块依赖
└── main.go               # 入口文件
```

## 数据库依赖

`storage/database.py` 使用 `~/.quantaly/quantaly.db`（由 quantaly 创建），Schema 完全依赖原项目定义。

## 注意事项

- 此目录代码**已冻结**，不接受功能修改
- 如需更新，请Fork原仓库并同步修改
- Go 依赖位于 `vendor/` 外层目录（go.mod/go.sum），使用前请执行 `go mod download`
