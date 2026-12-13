# 素材检索与 CSV 导出

[作业分支](https://github.com/Apiyaaaa/AI-Engineer-Quiz/tree/feature/asset-search-export) 从 `3aa137c` 创建。用 `git rev-parse HEAD` 查看当前提交，用 `git log --reverse --oneline 3aa137c..HEAD` 查看开发过程。

## 运行与复验

在分支根目录执行。演示数据只需生成一次，请使用空目录，和原版 `seed` 数据分开。

```bash
uv venv --python 3.12
uv pip install -e '.[dev]'
uv run --no-sync python -m pytest -q -rs

export KEEPSTACK_DATA_DIR=data/harbor KEEPSTACK_HOST=127.0.0.1
export KEEPSTACK_AI_ENABLED=false KEEPSTACK_OCR_ENABLED=false
uv run --no-sync python -m tests.harbor
uv run --no-sync python -m keepstack
```

打开 <http://127.0.0.1:8000>，使用原项目预填的本地演示账号登录。新目录生成 22 条素材，其中 21 条为 active。

1. 搜索 `harbor`，选择集合 **Harbor launch**，依次包含 `approved`、`campaign`，排除 `internal`。应有 15 条。
2. 限定类型为 `image` 后有 14 条。默认按最新时间排序，第一页 10 条，第二页 4 条。在第二页点 **Export all (CSV)**，文件应有 14 行数据，顺序与两页拼接一致。
3. 切换 **Oldest first** 后回到第一页，首条为 Harbor 03。再排除 `draft` 剩 13 条，同时排除 `approved` 则只导出表头。

服务运行时可在另一个终端执行 `uv run tests/browser_check.py`。它使用本机 Chrome，在独立环境安装 Playwright，验证两种窗口宽度下的真实下载、请求乱序、重试和下载失败提示。应用和默认测试都不依赖浏览器。

## 实测与取舍

- macOS 上从干净克隆安装，Python 3.10 和 3.12 各通过 30 项，跳过 2 项（未安装本地视觉模型和 Tesseract）。Chrome 1440 px、390 px 都通过。HTTP 测试还覆盖同一创建时间跨页、405 条全量导出、中文与换行、未登录访问，以及改标题、描述、增删标签后的新旧词检索和导出。
- 列表和 `GET /api/assets/export.csv` 共用筛选条件与排序。重复传 `tag` 表示全部包含，重复传 `exclude_tag` 表示任一命中即排除。按标签全名去重，使用子查询避免一条素材出现多次。保留 FTS5 前缀分词，空白不限关键词，纯标点返回零条。侧栏数字是全库统计。
- 按创建时间和唯一 ID 同向排序。每页 10 条，使用 LIMIT/OFFSET，深页成本随偏移量增加。数据不变时保证顺序一致，跨请求不保留快照。页面只提供关键词搜索。
- CSV 为带 BOM 的 UTF-8。`tags` 是按名称排序的 JSON 字符串数组，无标签为 `[]`。其余文本原样保留，处理不可信内容时请按文本导入。服务端每批取 200 条并批量查标签，浏览器收完整份文件后下载，大文件受浏览器内存限制。

题内功能均已完成。范围外保留原有单个素材文件的直链下载方式，该链接不会附带页面的 Bearer 请求头，可能返回 401。CSV 使用登录请求下载。
