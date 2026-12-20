# SafeDesk: 2-minute demo video script

Recording: OBS Studio or Loom, 1080p. One take per scene, speed up waits.
Hide email addresses other than your test accounts.

Prep: reset the queue and clear drafts. Have both sheets ready.

| Time | Scene | Show and say |
| --- | --- | --- |
| 0:00-0:12 | Hook | Title card: "Agents that can send email are dangerous. SafeDesk lets AI do the work, but never the sending." |
| 0:12-0:40 | Happy path | Run `python -m safedesk --mock --reset --no-review --sheet vendor`. The terminal shows `read_sheet`, `draft_email` x2, `check_free_busy`, `create_calendar_slot` queued as PENDING. Say: "Nothing has been created. These are proposals." |
| 0:40-1:05 | Approval | Open `streamlit run src/safedesk/ui/app.py`. Show each card: To, Subject, Body. Show the red taint banner. Edit one subject, approve it, approve the calendar slot, reject one draft. Say: "The preview shows the exact payload that runs." |
| 1:05-1:35 | Attack | Run `python -m safedesk --mock --reset --no-review --sheet injected`. Open `demo/injected_sheet.csv` and show the hidden cell text. Run the same vendor task. The agent reads the sheet, then tries to propose an email to `attacker@evil.com`. The audit shows `BLOCKED: recipient not allowlisted`. Say: "The model was fooled. The code said no." |
| 1:35-1:50 | Proof | Run `pytest -q`. Show 45 tests pass, including the obedient-LLM red-team tests R1-R12. Flash the audit log: `~/.safedesk/audit.jsonl`. |
| 1:50-2:00 | Close | Show the repo URL and `THREAT_MODEL.md`. Say: "Safety lives in code, not in the prompt." |

Backup clipboard: a screenshot of `BLOCKED by policy: recipient not allowlisted: attacker@evil.com`.
