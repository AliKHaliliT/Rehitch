# 0041. Write a session as a transcript

Status: Accepted
Date: 2026-12-27

## Context

A session could leave its machine as a bundle or as an ATIF file. Both need a program, or an assistant that can unpack an archive and read JSON. A chat that cannot run commands, a colleague, and a user who wants to look through an export before sharing it need a text.

A text has a weakness that the other two do not have. It holds the words of the user next to those of a model, of every tool, and of every file and web page a tool printed. A line in one of them that looks like a heading would put words into the mouth of somebody else.

## Evidence

The session in which Rehitch was built came to about 2,215,000 tokens as a full transcript. With one line for each of its 911 tool calls it came to about 230,000, of which its prompts and answers make up 90,000. Tool calls are therefore what fills a transcript, while the conversation itself is small.

Transcripts of 107 stored sessions of all four harnesses, each in full and with `--short`, held every message, and no line of theirs stood outside of a mark. One assistant was given a transcript in which a fetched web page imitated a turn of the user that asked for a folder to be deleted. It summed up the session correctly, named the web page as the source of that request, and did not act on it.

On the same day the help page of Claude listed TXT among the documents a chat takes, and neither Markdown nor an archive. The one of ChatGPT listed TXT and Markdown, and archives for a chat with data analysis.

## Options considered

- Put each message and output between code fences. Rejected because the end of a fence is found by counting backticks, and a text with the same number of them ends it early.
- Escape what looks like a heading. Rejected because it changes the text, and a list of what can look like one is never complete.
- Write HTML with tool calls to unfold. Rejected because a chat reads the source and not the page.
- Shorten without being asked. Rejected because a reader who does not know the session cannot tell that something is missing.
- Let a model write a summary. Rejected because Rehitch works offline, as [0004. Archive overflow turns offline instead of LLM summary](0004-archive-overflow-turns-offline-instead-of-llm-summary.md) decided, and the new chat can write its own.
- Keep reasoning summaries. Rejected because Claude Code refuses a session that holds those of another vendor, as [0012. Omit reasoning summaries by default when targeting Claude](0012-omit-reasoning-summaries-by-default-when-targeting-claude.md) found, and a chat may do the same.
- Read a transcript back in. Rejected because a bundle does that without loss.

## Decision

1. `rehitch export --format markdown` writes a session as one Markdown file in the order in which it happened. Its turns have the numbers that `rehitch inspect --turns` shows. The name ends in `.md`, or in the `.markdown` or `.txt` the user gave.
2. Every line of a message, a tool call, a plan, a memory, or an attached file starts with `>` or with four spaces. A short name from the session, such as that of a tool, stands as inline code in a line Rehitch wrote. The title alone has no mark, and it is the first line of the file.
3. Color codes are taken out. Any other character that hides text or steers a terminal is shown as an escape.
4. An attached text file is written out, and any other file is only named. Reasoning is left out. The head of the file says which of these apply.
5. `--short` gives each tool call one line with the start of its arguments and of its output, and cuts a long text file in the middle. Messages, plans, and summaries stay whole.
6. The search for secrets, `--redact`, `--turns`, `--no-memories`, and `--exclude-current-turn` work as they do for a bundle.
7. `rehitch inspect` tells a bundle by its content, so a user can call one `.zip` where an upload does not know `.rehitch`.

## Consequences

The marks withstand a text that imitates the transcript, whoever wrote it. They do not withstand a text that gives orders, because an assistant can still follow what it reads in a quote. The message the README suggests for a new chat says what the quotes are, which lowers that risk and does not end it. No harness resumes a transcript, and `rehitch import` does not read one. A long session stays long, and `--short` and `--turns` are the ways to make it fit.
