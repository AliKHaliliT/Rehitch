-- Table definitions copied from the database OpenCode 2.6.7 creates. The rows are synthetic.
CREATE TABLE `project` (
`id` text PRIMARY KEY,
`worktree` text NOT NULL,
`vcs` text,
`name` text,
`icon_url` text,
`icon_url_override` text,
`icon_color` text,
`time_created` integer NOT NULL,
`time_updated` integer NOT NULL,
`time_initialized` integer,
`time_active` integer DEFAULT 0 NOT NULL,
`time_archived` integer,
`sandboxes` text NOT NULL,
`commands` text
);
CREATE TABLE `session_v2` (
`id` text PRIMARY KEY,
`project_id` text NOT NULL,
`workspace_id` text,
`parent_id` text,
`fork_session_id` text,
`fork_boundary` text,
`slug` text NOT NULL,
`directory` text NOT NULL,
`path` text,
`title` text,
`version` text NOT NULL,
`share_url` text,
`summary_additions` integer,
`summary_deletions` integer,
`summary_files` integer,
`summary_diffs` text,
`metadata` text,
`cost` real DEFAULT 0 NOT NULL,
`tokens_input` integer DEFAULT 0 NOT NULL,
`tokens_output` integer DEFAULT 0 NOT NULL,
`tokens_reasoning` integer DEFAULT 0 NOT NULL,
`tokens_cache_read` integer DEFAULT 0 NOT NULL,
`tokens_cache_write` integer DEFAULT 0 NOT NULL,
`revert` text,
`permission` text,
`agent` text,
`model` text,
`time_created` integer NOT NULL,
`time_updated` integer NOT NULL,
`time_busy` integer,
`time_idle` integer,
`time_viewed` integer,
`idle_outcome` text,
`time_compacting` integer,
`time_archived` integer,
`time_suspended` integer,
`resume_attempts` integer DEFAULT 0 NOT NULL,
`doorbell` integer DEFAULT false NOT NULL,
CONSTRAINT `fk_session_v2_project_id_project_id_fk` FOREIGN KEY (`project_id`) REFERENCES `project`(`id`) ON DELETE CASCADE
);
CREATE TABLE `session_message` (
`id` text PRIMARY KEY,
`session_id` text NOT NULL,
`type` text NOT NULL,
`seq` integer NOT NULL,
`time_created` integer NOT NULL,
`time_updated` integer NOT NULL,
`data` text NOT NULL,
CONSTRAINT `fk_session_message_session_id_session_v2_id_fk` FOREIGN KEY (`session_id`) REFERENCES `session_v2`(`id`) ON DELETE CASCADE
);
CREATE TABLE `session_part` (
`message_id` text NOT NULL,
`session_id` text NOT NULL,
`ordinal` integer NOT NULL,
`type` text NOT NULL,
`call_id` text,
`time_created` integer NOT NULL,
`time_updated` integer NOT NULL,
`data` text NOT NULL,
CONSTRAINT `session_part_pk` PRIMARY KEY(`message_id`, `ordinal`),
CONSTRAINT `fk_session_part_message_id_session_message_id_fk` FOREIGN KEY (`message_id`) REFERENCES `session_message`(`id`) ON DELETE CASCADE,
CONSTRAINT `fk_session_part_session_id_session_v2_id_fk` FOREIGN KEY (`session_id`) REFERENCES `session_v2`(`id`) ON DELETE CASCADE
);
CREATE TABLE `blob` (
`hash` text PRIMARY KEY,
`mime` text NOT NULL,
`bytes` integer NOT NULL,
`width` integer,
`height` integer,
`data` blob NOT NULL,
`time_created` integer NOT NULL
);
INSERT INTO project (id, worktree, time_created, time_updated, sandboxes) VALUES ('prj_demo', '/workspace/demo', 0, 0, '[]');
INSERT INTO session_v2 (id, project_id, parent_id, slug, directory, title, version, cost, tokens_input, tokens_output, agent, model, permission, time_created, time_updated, time_idle, idle_outcome) VALUES ('ses_parent', 'prj_demo', NULL, 'ses_parent', '/workspace/demo', 'Review the invoice code', '2.6.7', 0.5, 120, 30, 'build', '{"id": "qwen3:8b", "providerID": "ollama"}', '[{"action": "*", "resource": "*", "effect": "allow"}]', 1796637600000, 1796637605000, 1796637605000, 'succeeded');
INSERT INTO session_v2 (id, project_id, parent_id, slug, directory, title, version, cost, tokens_input, tokens_output, agent, model, permission, time_created, time_updated, time_idle, idle_outcome) VALUES ('ses_child', 'prj_demo', 'ses_parent', 'ses_child', '/workspace/demo', 'Audit app.py', '2.6.7', 0.5, 120, 30, 'explore', '{"id": "qwen3:8b", "providerID": "ollama"}', NULL, 1796637601000, 1796637606000, 1796637606000, 'failed');
INSERT INTO session_v2 (id, project_id, parent_id, slug, directory, title, version, cost, tokens_input, tokens_output, agent, model, permission, time_created, time_updated, time_idle, idle_outcome) VALUES ('ses_grandchild', 'prj_demo', 'ses_child', 'ses_grandchild', '/workspace/demo', 'Check rounding', '2.6.7', 0.5, 120, 30, 'explore', '{"id": "qwen3:8b", "providerID": "ollama"}', NULL, 1796637602000, 1796637607000, 1796637607000, 'succeeded');
INSERT INTO session_message VALUES ('msg_z1', 'ses_parent', 'user', 1, 1796637601000, 1796637601000, '{"time": {"created": 1796637601000}, "text": "Review ses_child and this diagram.", "files": [{"mime": "image/png", "name": "diagram.png", "source": {"type": "inline"}, "uri": "media:294ad7145322ec19f8250cca8480a933f1ce8c9e2ad1038e7ae8930d55a6598a"}, {"mime": "image/png", "name": "lost.png", "source": {"type": "inline"}, "uri": "media:0000000000000000000000000000000000000000000000000000000000000000"}]}');
INSERT INTO session_message VALUES ('msg_y2', 'ses_parent', 'assistant', 2, 1796637602000, 1796637602000, '{"time": {"created": 1796637602000, "completed": 1796637602500}, "agent": "build", "model": {"id": "qwen3:8b", "providerID": "ollama"}, "content": []}');
INSERT INTO session_part VALUES ('msg_y2', 'ses_parent', 0, 'reasoning', NULL, 1796637602000, 1796637602000, '{"text": "An audit first.", "native": {"signature": "FAKE_OPENCODE_NATIVE"}}');
INSERT INTO session_part VALUES ('msg_y2', 'ses_parent', 1, 'text', NULL, 1796637602000, 1796637602000, '{"text": "I will ask a subagent."}');
INSERT INTO session_part VALUES ('msg_y2', 'ses_parent', 2, 'tool', 'call_1', 1796637602000, 1796637602000, '{"id": "call_1", "name": "subagent", "time": {"created": 1796637602000, "completed": 1796637602100}, "state": {"status": "completed", "input": {"agent": "explore", "description": "Audit app.py", "prompt": "Audit app.py"}, "content": [{"type": "text", "text": "The subagent is working in the background (sessionID: ses_child)."}], "metadata": {"sessionID": "ses_child", "status": "running"}}}');
INSERT INTO session_message VALUES ('msg_x3', 'ses_parent', 'synthetic', 3, 1796637603000, 1796637603000, '{"time": {"created": 1796637603000}, "text": "<background-result kind=\"subagent\" sessionID=\"ses_child\">Rounding is off.</background-result>"}');
INSERT INTO session_message VALUES ('msg_w4', 'ses_parent', 'assistant', 4, 1796637604000, 1796637604000, '{"time": {"created": 1796637604000, "completed": 1796637604500}, "agent": "build", "model": {"id": "qwen3:8b", "providerID": "ollama"}, "content": []}');
INSERT INTO session_part VALUES ('msg_w4', 'ses_parent', 0, 'text', NULL, 1796637604000, 1796637604000, '{"text": "The audit of ses_child found a rounding error."}');
INSERT INTO session_message VALUES ('msg_v5', 'ses_parent', 'idle', 5, 1796637605000, 1796637605000, '{"time": {"created": 1796637605000}, "outcome": "succeeded"}');
INSERT INTO session_message VALUES ('msg_c1', 'ses_child', 'user', 1, 1796637601000, 1796637601000, '{"time": {"created": 1796637601000}, "text": "Audit app.py"}');
INSERT INTO session_message VALUES ('msg_c2', 'ses_child', 'assistant', 2, 1796637602000, 1796637602000, '{"time": {"created": 1796637602000, "completed": 1796637602500}, "agent": "build", "model": {"id": "qwen3:8b", "providerID": "ollama"}, "content": []}');
INSERT INTO session_part VALUES ('msg_c2', 'ses_child', 0, 'tool', 'call_2', 1796637602000, 1796637602000, '{"id": "call_2", "name": "read", "time": {"created": 1796637602000, "completed": 1796637602100}, "state": {"status": "completed", "input": {"path": "app.py"}, "content": [{"type": "text", "text": "def total(): ..."}]}}');
INSERT INTO session_part VALUES ('msg_c2', 'ses_child', 1, 'text', NULL, 1796637602000, 1796637602000, '{"text": "Rounding is off."}');
INSERT INTO session_message VALUES ('msg_g1', 'ses_grandchild', 'user', 1, 1796637601000, 1796637601000, '{"time": {"created": 1796637601000}, "text": "Check rounding"}');
INSERT INTO session_message VALUES ('msg_g2', 'ses_grandchild', 'assistant', 2, 1796637602000, 1796637602000, '{"time": {"created": 1796637602000, "completed": 1796637602500}, "agent": "build", "model": {"id": "qwen3:8b", "providerID": "ollama"}, "content": []}');
INSERT INTO session_part VALUES ('msg_g2', 'ses_grandchild', 0, 'text', NULL, 1796637602000, 1796637602000, '{"text": "It rounds twice."}');
