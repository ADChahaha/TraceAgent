# test_documents_tree.md

对应测试文件：`document_service/tests/test_documents_tree.py`

## 验证内容

验证纯 HTML -> 编号目录树与 Markdown 块文件生成逻辑（原 `agent/tests/file_extraction_agent/test_documents.py` 下沉归属 `document_service`），确保表格合并单元格、重名段落/标题防覆盖、嵌套列表、自然数字前缀排序与空输入校验保持稳定。

## 测试函数

| 函数 | 验证内容 |
| --- | --- |
| `test_table_preserves_merged_cells_and_wider_rows` | 跨行/跨列及含 `|` 转义的 HTML 表格正确展开为规范 Markdown 表格。 |
| `test_materialize_tree_writes_real_files_for_multiple_documents` | 多个同名文档按顺序分配 `001-`、`002-` 顶层目录后缀。 |
| `test_tree_entries_respect_depth_and_file_kinds` | 文档内多 `h1` 分别建立一级目录及正确目录项类型。 |
| `test_tree_writes_paragraph_list_and_table_as_one_markdown_file` | 重名段落按序号区分，读取 `.md` 内容无误。 |
| `test_tree_writes_list_with_nested_markdown` | 嵌套无序列表正确缩进输出为单个 `.md` 文件。 |
| `test_tree_writes_table_as_one_markdown_file` | 带标题表格汇总为单个 Markdown 文件。 |
| `test_tree_orders_entries_by_numeric_prefix` | 同级块严格按三位数字前缀顺序排列而非字面文本排序。 |
| `test_materialize_tree_rejects_document_without_filename_or_html` | 缺 `filename` 或 `html` 时拒绝生成。 |
