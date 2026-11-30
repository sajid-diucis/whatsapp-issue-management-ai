# Issue Lifecycle

> Design document (Step 2). Defines statuses, transitions, assignment, escalation, overdue tracking, and resolution rules for the MVP.

## 1. Status model

| Status | Meaning | Set by |
|---|---|---|
| `NEW` | Issue is created from one or more reports; not yet handled | System (pipeline) |
| `ASSIGNED` | An admin has taken or been assigned the issue | Admin |
| `IN_PROGRESS` | Active work is happening on the issue | Admin |
| `WAITING` | Blocked awaiting reporter/third-party response; has a `waiting_since` | Admin |
| `RESOLVED` | A resolution has been confirmed; awaiting optional closure confirmation | Admin (via rules below) |
| `CLOSED` | Final state; no further follow-up expected | Admin / system rule |

`NEW` and `ASSIGNED` are both "open" and tracked by overdue logic. `RESOLVED` and `CLOSED` are terminal tracking states — `RESOLVED` still allows reopening; `CLOSED` is agreed final.

## 2. Allowed transitions

Transitions are enforced by the issue engine (conventional code, not AI).

| From | To | Who | Condition / rule |
|---|---|---|---|
| `NEW` | `ASSIGNED` | Admin | Assignee chosen on dashboard |
| `NEW` | `IN_PROGRESS` | Admin | Direct start |
| `NEW` | `WAITING` | Admin | Waiting on reporter/third party |
| `ASSIGNED` | `IN_PROGRESS` | Admin | Work started |
| `IN_PROGRESS` | `WAITING` | Admin | Blocked; requires follow-up later |
| `IN_PROGRESS` | `RESOLVED` | Admin | Confirmed fixed (see §7) |
| `WAITING` | `IN_PROGRESS` | Admin | Response received / work resumed |
| `WAITING` | `RESOLVED` | Admin | Confirmed fixed |
| `RESOLVED` | `CLOSED` | Admin or system rule | Closure confirmation; or auto-close after grace period (config) |
| `RESOLVED` | `IN_PROGRESS` | Admin or system rule | Reopened (see §7) |
| `RESOLVED` | `NEW` | System rule | Reopened and unassigned (if assignee dropped) |
| `CLOSED` | `IN_PROGRESS` | Admin | Reopen with reason; history records the original close |
| any non-terminal | `WAITING` | Admin | Blocked at any point |

Forbidden transitions: `NEW → RESOLVED` directly (resolution must go through an assigned/worked state or explicit admin confirmation), and any AI-driven status change. AI never appears as an actor in the transition table.

## 3. Actors

- **Admin** — dashboard user; the only actor allowed to change administrative state.
- **System** — the scheduler/jobs; performs rule-based actions such as auto-close after a grace period and reopening on a confirmed "still broken" report.
- **AI** — never a transition actor. AI produces *observations* (candidate facts such as "reporter says still broken" or "reporter says fixed"), which jobs or admins may act on under explicit rules.

## 4. Assignment

- Assignments are created from the dashboard (issue detail → assign).
- Re-assignment is allowed and creates a new `assignments` row; history is preserved.
- Unassigning returns the issue to `NEW` (if it had no progress) or `IN_PROGRESS → NEW` is not allowed when there is progress; the issue is marked unassigned and remains `IN_PROGRESS`/`WAITING` (open decision below).
- Every issue must have `assignee` or an explicit `follow_up_at` so nothing is untracked.

## 5. Escalation

Escalation is rule-based and recorded in `issue_status_history` + a dedicated escalation log entry:

- Trigger: overdue beyond SLA, or no update within an inactivity window, or repeated reports of the same unresolved issue, or high-priority issue unassigned beyond a threshold.
- Levels: `normal → escalated` (configurable). Escalation sets `escalated_at`, creates a notification for admins, and forces the issue into the follow-up queue.
- De-escalation happens when the issue is worked (status change / update).

SLA durations are configuration (env vars / settings table), so thresholds can change without code changes.

## 6. Overdue tracking

- `due_at` is computed on assignment from priority-based SLA (or set manually).
- A scheduled job scans for open issues where `due_at < now()` → sets `overdue: true` (derived), surfaces badges on the dashboard, and ensures a follow-up exists.
- Recomputing due dates happens on status change and on each update.

## 7. Resolution and reopening

Resolution rules (AI never decides resolution):

1. When AI classifies a message as a **resolution signal** ("fixed", "resolved", "problem solved"), it records an `ai_decisions` observation attached to the issue — it does **not** change status.
2. **Admin confirm path (default):** the observation appears on the issue detail as "suggested resolution"; the admin confirms → `RESOLVED`.
3. **Auto-confirm path (optional, config):** if the resolution comes from the *originating reporter* in the originating channel and the issue has had an update in the last N days, the rule may auto-transition to `RESOLVED`. This is disabled by default; enabling it is an explicit admin decision.
4. **Reopen:** any subsequent report classified as "same issue, still unresolved" after `RESOLVED` triggers a rule → reopen to `IN_PROGRESS` (or `NEW` if unassigned), recording the original close and the reopen reason. Admin can always reopen manually from `CLOSED`.
5. Closure: `RESOLVED` → `CLOSED` by admin confirmation, or by an auto-close job after a configurable grace period during which no reopening occurred.

## 8. Status-change history

- All transitions append a row to `issue_status_history` (`issue_id`, `from_status`, `to_status`, `actor_type`, `actor_id`, `source` (`system`/`admin`), `reason`, `created_at`).
- The current status is denormalized on `issues` for query speed; the history table is the source of truth and is never rewritten.

## 9. AI boundary (explicit)

- AI may: classify messages, detect resolution *signals*, recommend similar issues, summarize history, and draft follow-up content.
- AI may not: change status, assign, unassign, escalate, close, or mark resolved. All such actions require authorized rules or an admin.

## 10. Open decisions

- Whether unassigning an in-progress issue should reset it to `NEW`.
- Auto-close grace period length (default suggestion: 7 days after `RESOLVED` with no reopen).
- SLA durations per priority (defaults suggested in roadmap: high 1 day, normal 3 days, low 7 days).
- Whether `WAITING` should pause overdue counting (recommended: yes, but reveal waiting time on the dashboard).