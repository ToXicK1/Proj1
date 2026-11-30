"""QA & Security Workbench, part 3a: test runs, results, evidence and the defect board.

Creates qa_runs, qa_results, qa_evidence, qa_defects and qa_defect_events, then moves every existing defect onto the
board: each ticket of kind 'defect' and each client feedback of kind 'defect' becomes a `defect` work record in state
New, with its source recorded, for QA to triage. The tickets and feedback themselves stay as they were.

Revision ID: 0039_qa_workbench
Revises: 0038_project_standards
Create Date: 2026-11-30 14:00:00.000000
"""
import hashlib
import json
import uuid

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0039_qa_workbench'
down_revision = '0038_project_standards'
branch_labels = None
depends_on = None

JSONB = postgresql.JSONB(astext_type=sa.Text())
NOW = sa.text('now()')


def upgrade() -> None:
    op.create_table('qa_runs',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('organization_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('number', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('suite_item_id', sa.Uuid(), nullable=True),
    sa.Column('commit_sha', sa.String(length=40), nullable=False),
    sa.Column('commit_source', sa.String(length=80), nullable=False),
    sa.Column('summary', JSONB, nullable=False),
    sa.Column('started_by_user_id', sa.Uuid(), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("kind in ('manual', 'automated')", name=op.f('ck_qa_runs_kind_valid')),
    sa.CheckConstraint("status in ('in_progress', 'completed', 'aborted')", name=op.f('ck_qa_runs_status_valid')),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], name=op.f('fk_qa_runs_organization_id_organizations')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_qa_runs_project_id_projects')),
    sa.ForeignKeyConstraint(['started_by_user_id'], ['users.id'], name=op.f('fk_qa_runs_started_by_user_id_users')),
    sa.ForeignKeyConstraint(['suite_item_id'], ['work_items.id'], name=op.f('fk_qa_runs_suite_item_id_work_items')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_qa_runs')),
    sa.UniqueConstraint('project_id', 'number', name='uq_qa_run_number')
    )
    op.create_index(op.f('ix_qa_runs_project_id'), 'qa_runs', ['project_id'], unique=False)
    op.create_table('qa_results',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('run_id', sa.Uuid(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('case_item_id', sa.Uuid(), nullable=False),
    sa.Column('case_version_id', sa.Uuid(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('steps', JSONB, nullable=False),
    sa.Column('notes', sa.Text(), nullable=False),
    sa.Column('executed_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('executed_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("status in ('not_run', 'passed', 'failed', 'blocked', 'skipped')", name=op.f('ck_qa_results_status_valid')),
    sa.ForeignKeyConstraint(['case_item_id'], ['work_items.id'], name=op.f('fk_qa_results_case_item_id_work_items')),
    sa.ForeignKeyConstraint(['case_version_id'], ['work_item_versions.id'], name=op.f('fk_qa_results_case_version_id_work_item_versions')),
    sa.ForeignKeyConstraint(['executed_by_user_id'], ['users.id'], name=op.f('fk_qa_results_executed_by_user_id_users')),
    sa.ForeignKeyConstraint(['run_id'], ['qa_runs.id'], name=op.f('fk_qa_results_run_id_qa_runs')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_qa_results')),
    sa.UniqueConstraint('run_id', 'case_item_id', name='uq_qa_result_case')
    )
    op.create_index(op.f('ix_qa_results_case_item_id'), 'qa_results', ['case_item_id'], unique=False)
    op.create_index(op.f('ix_qa_results_run_id'), 'qa_results', ['run_id'], unique=False)
    op.create_table('qa_evidence',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('result_id', sa.Uuid(), nullable=False),
    sa.Column('stored_object_id', sa.Uuid(), nullable=False),
    sa.Column('filename', sa.String(length=200), nullable=False),
    sa.Column('content_type', sa.String(length=120), nullable=False),
    sa.Column('size_bytes', sa.Integer(), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('uploaded_by_user_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_qa_evidence_project_id_projects')),
    sa.ForeignKeyConstraint(['result_id'], ['qa_results.id'], name=op.f('fk_qa_evidence_result_id_qa_results')),
    sa.ForeignKeyConstraint(['stored_object_id'], ['stored_objects.id'], name=op.f('fk_qa_evidence_stored_object_id_stored_objects')),
    sa.ForeignKeyConstraint(['uploaded_by_user_id'], ['users.id'], name=op.f('fk_qa_evidence_uploaded_by_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_qa_evidence'))
    )
    op.create_index(op.f('ix_qa_evidence_project_id'), 'qa_evidence', ['project_id'], unique=False)
    op.create_index(op.f('ix_qa_evidence_result_id'), 'qa_evidence', ['result_id'], unique=False)
    op.create_table('qa_defects',
    sa.Column('item_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('state', sa.String(length=24), nullable=False),
    sa.Column('assignee_user_id', sa.Uuid(), nullable=True),
    sa.Column('found_in_result_id', sa.Uuid(), nullable=True),
    sa.Column('fixed_in_change_set_id', sa.Uuid(), nullable=True),
    sa.Column('fixed_in_sha', sa.String(length=40), nullable=False),
    sa.Column('fixed_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('retest_result_id', sa.Uuid(), nullable=True),
    sa.Column('source', JSONB, nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
    sa.CheckConstraint("state in ('new', 'triaged', 'assigned', 'in_progress', 'fixed', 'ready_for_retest', 'retesting', 'closed', 'reopened')", name=op.f('ck_qa_defects_state_valid')),
    sa.ForeignKeyConstraint(['assignee_user_id'], ['users.id'], name=op.f('fk_qa_defects_assignee_user_id_users')),
    sa.ForeignKeyConstraint(['fixed_by_user_id'], ['users.id'], name=op.f('fk_qa_defects_fixed_by_user_id_users')),
    sa.ForeignKeyConstraint(['fixed_in_change_set_id'], ['change_sets.id'], name=op.f('fk_qa_defects_fixed_in_change_set_id_change_sets')),
    sa.ForeignKeyConstraint(['found_in_result_id'], ['qa_results.id'], name=op.f('fk_qa_defects_found_in_result_id_qa_results')),
    sa.ForeignKeyConstraint(['item_id'], ['work_items.id'], name=op.f('fk_qa_defects_item_id_work_items')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_qa_defects_project_id_projects')),
    sa.ForeignKeyConstraint(['retest_result_id'], ['qa_results.id'], name=op.f('fk_qa_defects_retest_result_id_qa_results')),
    sa.PrimaryKeyConstraint('item_id', name=op.f('pk_qa_defects'))
    )
    op.create_index(op.f('ix_qa_defects_assignee_user_id'), 'qa_defects', ['assignee_user_id'], unique=False)
    op.create_index(op.f('ix_qa_defects_project_id'), 'qa_defects', ['project_id'], unique=False)
    op.create_table('qa_defect_events',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('defect_item_id', sa.Uuid(), nullable=False),
    sa.Column('from_state', sa.String(length=24), nullable=False),
    sa.Column('to_state', sa.String(length=24), nullable=False),
    sa.Column('actor_user_id', sa.Uuid(), nullable=True),
    sa.Column('note', sa.String(length=2000), nullable=False),
    sa.Column('sha', sa.String(length=40), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
    sa.ForeignKeyConstraint(['actor_user_id'], ['users.id'], name=op.f('fk_qa_defect_events_actor_user_id_users')),
    sa.ForeignKeyConstraint(['defect_item_id'], ['qa_defects.item_id'], name=op.f('fk_qa_defect_events_defect_item_id_qa_defects')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_qa_defect_events'))
    )
    op.create_index(op.f('ix_qa_defect_events_defect_item_id'), 'qa_defect_events', ['defect_item_id'], unique=False)
    _move_defects_to_board()


def _sha(title: str, body: dict) -> str:  # the same content hash as app/work/service._sha
    return hashlib.sha256(json.dumps({"t": title, "b": body, "p": "confirmed"}, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def _move_defects_to_board() -> None:
    bind = op.get_bind()
    reported = [
        (r.project_id, r.organization_id, r.title, {"actual": (r.body or r.title)[:20000], "severity": "medium",
                                                    "reported_by": f"ticket #{r.number}"}, {"ticket": r.number})
        for r in bind.execute(sa.text("select project_id, organization_id, number, title, body from tickets "
                                      "where kind = 'defect' order by created_at"))
    ]
    for r in bind.execute(sa.text("select id, project_id, organization_id, summary, details from owner_feedback "
                                  "where kind = 'defect' order by created_at")):
        d = r.details or {}
        severity = d.get("severity") if d.get("severity") in ("critical", "high", "medium", "low") else "medium"
        body = {"actual": str(d.get("actual") or r.summary)[:20000], "severity": severity, "reported_by": "the client"}
        if d.get("expected"):
            body["expected"] = str(d["expected"])[:20000]
        if d.get("steps"):
            body["steps_to_reproduce"] = str(d["steps"])[:20000]
        reported.append((r.project_id, r.organization_id, r.summary, body, {"feedback": str(r.id)}))
    counters: dict = {}
    for project_id, org_id, title, body, source in reported:
        if project_id not in counters:
            counters[project_id] = bind.execute(sa.text(
                "select count(*) from work_items where project_id = :p and key like 'DEF-%'"), {"p": project_id}
            ).scalar_one()
        counters[project_id] += 1
        item_id, version_id = uuid.uuid4(), uuid.uuid4()
        title = (title or "Reported defect").strip()[:300] or "Reported defect"
        bind.execute(sa.text(
            "insert into work_items (id, organization_id, project_id, department, kind, key, title, status, "
            "provenance, current_version_id, current_version) values (:i, :o, :p, 'qa_security', 'defect', :k, :t, "
            "'draft', 'confirmed', :v, 1)"),
            {"i": item_id, "o": org_id, "p": project_id, "k": f"DEF-{counters[project_id]:03d}", "t": title,
             "v": version_id})
        bind.execute(sa.text(
            "insert into work_item_versions (id, item_id, number, title, body, provenance, sha256, author_type, "
            "author_agent, reason, sources) values (:v, :i, 1, :t, cast(:b as jsonb), 'confirmed', :s, 'system', "
            "'platform', 'moved to the defect board', cast(:src as jsonb))"),
            {"v": version_id, "i": item_id, "t": title, "b": json.dumps(body), "s": _sha(title, body),
             "src": json.dumps([source])})
        bind.execute(sa.text(
            "insert into qa_defects (item_id, project_id, state, fixed_in_sha, source) "
            "values (:i, :p, 'new', '', cast(:src as jsonb))"),
            {"i": item_id, "p": project_id, "src": json.dumps(source)})
        bind.execute(sa.text(
            "insert into qa_defect_events (id, defect_item_id, from_state, to_state, note, sha) "
            "values (:e, :i, '', 'new', 'moved to the defect board from the earlier defect reports', '')"),
            {"e": uuid.uuid4(), "i": item_id})


def downgrade() -> None:
    op.drop_index(op.f('ix_qa_defect_events_defect_item_id'), table_name='qa_defect_events')
    op.drop_table('qa_defect_events')
    op.drop_index(op.f('ix_qa_defects_project_id'), table_name='qa_defects')
    op.drop_index(op.f('ix_qa_defects_assignee_user_id'), table_name='qa_defects')
    op.drop_table('qa_defects')
    op.drop_index(op.f('ix_qa_evidence_result_id'), table_name='qa_evidence')
    op.drop_index(op.f('ix_qa_evidence_project_id'), table_name='qa_evidence')
    op.drop_table('qa_evidence')
    op.drop_index(op.f('ix_qa_results_run_id'), table_name='qa_results')
    op.drop_index(op.f('ix_qa_results_case_item_id'), table_name='qa_results')
    op.drop_table('qa_results')
    op.drop_index(op.f('ix_qa_runs_project_id'), table_name='qa_runs')
    op.drop_table('qa_runs')
    # The defect records the upgrade made stay as ordinary records (versions are append-only).
