# OpenClaw Infinite Conversation

**Keep your conversation. Manage your database.**

We wanted to keep one long-running conversation without losing the ability to look up older exchanges. The active transcript kept growing. Our solution was to move an older prefix to a local searchable archive and retain recent history in the session. The archive does not enlarge the context window, guarantee recall, or put older messages back into prompts automatically.

This is a reference implementation extracted from an operating installation, not a supported OpenClaw maintenance command. No live database, credentials or gateway access are needed for the demo. Some internal diagnostics retain their original Russian wording.

## Try the safe part

Use Python 3.11+ with SQLite FTS5. Run `python3 -B demo.py` from this directory. An optional `zstandard` module enables the compressed event case. The demo creates two synthetic session histories in a temporary directory. It checks a gapped sequence, excludes the header, retained tail and unrelated session, verifies an archive and searches it. It deliberately damages **only the temporary archive** to test mismatch and omission detection and checks that the source bytes have not changed. Expect `PASS` and a zstd flag.

## How it works

1. [archive.py](archive.py) selects a candidate cut by count or logical size. That number alone **is not a safe boundary**. For this schema seq 0 is the header, and only 0 < seq < cut is archived. Check the active checkpoint, all dependency edges and complete tool exchanges independently.
2. `build_archive` reads a frozen SQLite source, decodes JSON or Zstandard, stores selected event fields and bodies in `events`, provenance in `meta`, and indexes bodies with FTS5. Use a fresh absolute output path in a private directory. The archive contains plaintext conversation data and identifiers. Never publish it. The builder materializes the prefix in memory. Budget space for backup, archive, working copy and VACUUM.
3. Compare sequence sets **in both directions** and each projected record. Check metadata, integrity and a known search hit separately. `search` tries AND then OR; an empty result can also indicate an FTS error. Its optional deduplication key is not proof of integrity. The archive is not a full restore image.
4. [rotation.md](rotation.md) shows the original offline backup, transaction, parent-link handling, index and watermark maintenance and post-checks. It is a **non-runnable source excerpt**: no service controls, live paths or operator launcher. The host gate is replaced with an unconditional refusal. Do not paste this into a live database. Read the [adaptation and recovery checklist](skill/SKILL.md) before designing a local variant.

Compared with the deployed scripts, the public extracts omit operational wrappers, remote/vector search, local defaults and deployment comments. They use explicit archive ownership, escaped read-only paths and conservative journal settings. The demo is new and does not test the destructive transaction. No compatibility claim for a specific current OpenClaw release: verify the installed schema and supported alternatives first.

## Field results

Two historical offline runs of the original implementation, before OpenClaw 2026.12.23:

| Sample | Logical transcript before | After | Archived events |
|---|---:|---:|---:|
| A | 129.1 MiB | 80.1 MiB | 9,222 |
| B | 187.3 MiB | 77.9 MiB | 2,797 |

These are not whole database sizes or measurements of recall latency. We checked archive identities and content and tested session reads and writes after maintenance. See [the upstream discussion](https://github.com/openclaw/openclaw/issues/216716#issuecomment-8196744762). This is a snapshot, not a promise to support future schema changes.
