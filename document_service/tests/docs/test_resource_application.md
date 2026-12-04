# 会话资源入口测试

prepare_session_resources 的真实输入是 session_id + 上传文件 + remove_raw；桶内 raw 是事实来源，上传仅解析新批次并增量写入知识库，纯删除按 source_id 裁剪。本文件验证核心上传/删除行为与校验；增量编码、向量复用与损坏知识库拒绝测试见 `test_resource_incremental.md`。

- `test_upload_writes_raw_to_session_bucket_and_publishes_parsed_documents`：新批次写入会话桶 `raw/`，publish 收到按文件解析出的 HTML，返回的 raw 引用指向固定桶，且写入知识库。
- `test_second_upload_reuses_bucket_and_keeps_previous_raws`：同一 session 二次上传不新建桶，返回新旧 raw 的全量引用与新 `?rev=`，publish 只收到新批次文档。
- `test_remove_raw_with_empty_files_deletes_object_and_prunes`：空批次 + remove_raw 合法（backend remove_file 的调用形状），桶内目标被删除，调用知识库按源删除而不调用全量 publish。
- `test_remove_last_raw_clears_published_artifacts`：移除最后一个 raw 返回空引用，桶内 raw 与知识库均清空。
- `test_unknown_remove_target_is_ignored`：remove_raw 指向桶内不存在的文件时幂等跳过，不影响其余资源。
- `test_same_name_upload_replaces_raw`：同名上传覆盖桶内 raw 字节，引用仍只有一个。
- `test_empty_request_without_removal_is_rejected`：files 与 remove_raw 全空时拒绝（纯空请求无意义）。
- `test_invalid_session_id_is_rejected`：空、空白、含路径分隔符或 `.`/`..` 的 session_id 一律拒绝，防止推导出不安全的桶名。
- `test_remove_raw_must_be_raw_in_session_bucket`：type 非 raw、桶不匹配、非 s3:// 定位都被拒绝。
- `test_upload_parses_only_new_files`：第二次上传只解析新 b.pdf，旧 a.pdf 不重复解析。
- `test_upload_rejects_invalid_filename_or_content`：空文件名、路径分隔符、空内容在写桶前失败，不产生半成品。
- `test_invalid_batch_never_parses`：合并后批次含不支持类型时，任何文件都不开始解析。
- `test_failed_parse_leaves_session_bucket_unchanged`：解析失败发生在任何写桶之前，会话桶保持原状（无孤儿 raw、知识库不变），坏文件不毒化同一会话的后续上传。
- `test_preparation_reuses_model_for_tokenization`：对 OpenVINO/Torch 分别执行两次真实构建发布，确认只构造一个模型，分块与编码共用其 tokenizer，并验证向量写入知识库。
