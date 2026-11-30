# Phase 7 — Task Management and Field Performance

## 1. Executive Overview & Architecture

Phase 7 of the Civora Control Plane turns verified field submissions and messaging records into trackable project tasks and reproducible field performance assessments.

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                          FIELD SUBMISSIONS & MESSAGING                      │
│        (WhatsApp Cloud API, Telegram Bot, Web Ingestion, Direct Uploads)    │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                       │ Raw verified evidence
                                       ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                       TASK MANAGEMENT & EXECUTION (apps.tasks)              │
│  - Task creation with WBS code generation & priority levels                 │
│  - Multi-personnel delegation (owner, collaborator, verifier)               │
│  - Strict Evidence-Backed Sign-off (Submission + Attachment + Reviewer)     │
│  - Automated Overdue & SLA Tracking                                         │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                       │ Verifiable task completion
                                       ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                  FIELD PERFORMANCE & COMPLIANCE (apps.performance)          │
│  - Configurable Reporting Policy (75%–80% compliance threshold)             │
│  - Mathematical Scoring Engines (Reporting Compliance % & Task Completion %)│
│  - Anti-gaming / Flood Prevention (1 qualifying slot per cadence unit)      │
│  - Audited Performance Overrides & Statutory Leave Exclusions               │
│  - STATUTORY DECOUPLING: Metrics strictly decoupled from payroll deductions │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                       │ REST API v1
                                       ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                               FRONTEND CLIENTS                              │
│  ┌──────────────────────────────────┐    ┌────────────────────────────────┐ │
│  │     Civora Engineer Dashboard    │    │      Civora Admin Portal       │ │
│  │ - Activity & Tasks Kanban/List   │    │ - Governance Policy Controls   │ │
│  │ - Evidence Review & Sign-Off     │    │ - Exception & Override Auditing│ │
│  │ - Individual & Team Performance  │    │ - Cross-Project Performance    │ │
│  └──────────────────────────────────┘    └────────────────────────────────┘ │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 2. Non-Negotiable Statutory & Engineering Principles

1. **A Message is NOT Proof of Completion:**
   A WhatsApp message or Telegram photo represents evidence of communication, not automatic verification of task delivery. Task completion strictly requires verified evidence (`Submission` / `SubmissionAttachment`) and formal sign-off by an authorized engineer.
2. **Statutory Decoupling from Payroll:**
   In compliance with Nigerian Labour Act standards and Civora Governance Charter requirements, compliance metrics (75% or 80%) serve exclusively as technical project quality indicators. **They must never trigger automated salary deductions or disciplinary payroll withholding.**
3. **Audited Override Authority:**
   Any modification to scores (approved leave, site closure, weather delay, reassigned duty) requires an auditable `PerformanceException` record with an explicit reason, duration, and approving officer.
4. **Stakeholder Privacy Shield:**
   Read-only external stakeholders (`read_only_stakeholder`) can see aggregated project compliance and task velocity, but internal reviewer notes and disciplinary exception records are masked.

---

## 3. Mathematical Scoring Engine & Calculation Rules

### 3.1. Reporting Compliance Percentage
$$\text{Compliance } \% = \min\left(100,\, \frac{\text{Qualifying Periods Completed}}{\max(1,\, \text{Required Periods} - \text{Approved Exceptions})} \times 100\right)$$

* **Required Periods by Cadence:**
  * `daily`: 6 working days (Mon–Sat standard Nigerian construction schedule).
  * `twice_weekly`: 2 periods.
  * `weekly`: 1 period.
* **Anti-Gaming / Flood Prevention:**
  Submitting multiple WhatsApp photos on one day counts as **1 qualifying slot** for that calendar date, preventing artificial score inflation.
* **Qualifying Submissions Criteria:**
  Must be sender-verified (`sender_verification_status == 'verified'`) and not rejected.

### 3.2. Task Completion Percentage
$$\text{Task Completion } \% = \begin{cases} 100.0 & \text{if } \text{Tasks Due} = 0 \\ \frac{\text{Tasks Accepted}}{\text{Tasks Due}} \times 100 & \text{otherwise} \end{cases}$$

### 3.3. Overdue Task Detection
$$\text{Is Overdue} \iff \text{status} \in \{\text{'pending'}, \text{'in\_progress'}\} \land \text{due\_date} < \text{timezone.now()}$$

Runs on demand during query evaluation and via scheduled Celery heartbeat (`apps/tasks/tasks.py:check_overdue_tasks_job`).

---

## 4. REST API Endpoints

### 4.1. Tasks Subsystem (`/api/v1/tasks/`)
* `GET /api/v1/tasks/`: List authorized project tasks and WBS activities (supports `?projectId=`, `?status=`, `?assigneeId=`).
* `POST /api/v1/tasks/`: Create a task or project activity with deterministic code generation (`TSK-<PROJ>-XXXX`).
* `GET /api/v1/tasks/<uuid:task_id>/`: Detailed task view including evidence and assignment history.
* `PATCH /api/v1/tasks/<uuid:task_id>/`: Update status, priority, description, or notes.
* `POST /api/v1/tasks/<uuid:task_id>/complete/`: Formal engineering sign-off with evidence verification.
* `POST /api/v1/tasks/<uuid:task_id>/evidence/`: Link a field submission or attachment as completion evidence.
* `POST /api/v1/tasks/<uuid:task_id>/assign/`: Delegate task assignment (`owner`, `collaborator`, `verifier`).

### 4.2. Performance Subsystem (`/api/v1/performance/`)
* `GET /api/v1/performance/assessments/`: List computed assessments for personnel in authorized projects (supports `?projectId=`, `?period=`, `?personnelId=`).
* `GET /api/v1/performance/policy/`: Get active organizational reporting policy and compliance threshold.
* `PATCH /api/v1/performance/policy/`: Update compliance threshold (e.g., from 80% to 75%) and cadences.
* `GET /api/v1/performance/exceptions/`: List audited performance exceptions.
* `POST /api/v1/performance/exceptions/`: Record an audited exception (approved medical leave, weather delay, site closure) with automatic real-time score recalculation.
* `GET /api/v1/performance/summary/`: Aggregated KPIs across all monitored personnel.

---

## 5. Verification & Acceptance Criteria

| Requirement | Acceptance Criterion | Verification Status |
| :--- | :--- | :--- |
| **Task Creation & Assignment** | Deterministic codes generated (`TSK-<PROJ>-XXXX`), assignments with roles tracked. | **VERIFIED** |
| **Evidence Linking Gate** | Tasks requiring evidence cannot be signed off without verified evidence attachments. | **VERIFIED** |
| **Formal Sign-off** | Formal sign-off records `verified_by`, `completed_at`, `acceptance_notes`, and audit trail. | **VERIFIED** |
| **Overdue Detection** | Past due dates transition pending/in_progress tasks to `overdue`. | **VERIFIED** |
| **Anti-Gaming Scoring** | Multiple submissions in one day count as a single qualifying slot. | **VERIFIED** |
| **Audited Overrides** | Approved exceptions reduce denominator and trigger instant score recalculation. | **VERIFIED** |
| **Configurable Threshold** | Target threshold (75%–80%) is configurable per organization. | **VERIFIED** |
| **Payroll Decoupling** | Statutory notice decoupling scores from automated payroll is permanently enforced. | **VERIFIED** |
| **Stakeholder Privacy** | Read-only stakeholders have sensitive internal reviewer notes masked. | **VERIFIED** |
