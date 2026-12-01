"""QA & Security Workbench, part 3b: automated runs, the files jobs produce, and dependency fetches.

Adds execution_artifacts (files an executor job hands over, until the worker stores them), qa_runs.execution_job_id
and qa_runs.report, run-level evidence (qa_evidence.run_id; result_id becomes optional), and qa_dependency_fetches
(the administrator-approved jobs that alone may download a project's pinned dependencies).

Revision ID: 0040_qa_automated_runs
Revises: 0039_qa_workbench
Create Date: 2026-11-30 18:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0040_qa_automated_runs'
down_revision = '0039_qa_workbench'
branch_labels = None
depends_on = None

JSONB = postgresql.JSONB(astext_type=sa.Text())
NOW = sa.text('now()')


def upgrade() -> None:
    op.create_table('execution_artifacts',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('job_id', sa.Uuid(), nullable=False),
    sa.Column('path', sa.String(length=300), nullable=False),
    sa.Column('content_type', sa.String(length=120), nullable=False),
    sa.Column('size_bytes', sa.Integer(), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('data', sa.LargeBinary(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
    sa.ForeignKeyConstraint(['job_id'], ['execution_jobs.id'], name=op.f('fk_execution_artifacts_job_id_execution_jobs')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_execution_artifacts'))
    )
    op.create_index(op.f('ix_execution_artifacts_job_id'), 'execution_artifacts', ['job_id'], unique=False)
    op.add_column('qa_runs', sa.Column('execution_job_id', sa.Uuid(), nullable=True))
    op.add_column('qa_runs', sa.Column('report', JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False))
    op.create_foreign_key(op.f('fk_qa_runs_execution_job_id_execution_jobs'), 'qa_runs', 'execution_jobs',
                          ['execution_job_id'], ['id'])
    op.add_column('qa_evidence', sa.Column('run_id', sa.Uuid(), nullable=True))
    op.create_foreign_key(op.f('fk_qa_evidence_run_id_qa_runs'), 'qa_evidence', 'qa_runs', ['run_id'], ['id'])
    op.create_index(op.f('ix_qa_evidence_run_id'), 'qa_evidence', ['run_id'], unique=False)
    op.alter_column('qa_evidence', 'result_id', existing_type=sa.Uuid(), nullable=True)
    op.alter_column('qa_evidence', 'uploaded_by_user_id', existing_type=sa.Uuid(), nullable=True)
    op.create_check_constraint(op.f('ck_qa_evidence_belongs'), 'qa_evidence',
                               'result_id is not null or run_id is not null')
    op.create_table('qa_dependency_fetches',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('organization_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('number', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('commit_sha', sa.String(length=40), nullable=False),
    sa.Column('commit_source', sa.String(length=80), nullable=False),
    sa.Column('reason', sa.String(length=1000), nullable=False),
    sa.Column('requested_by_user_id', sa.Uuid(), nullable=False),
    sa.Column('decided_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('decision_note', sa.String(length=1000), nullable=False),
    sa.Column('execution_job_id', sa.Uuid(), nullable=True),
    sa.Column('locks', JSONB, nullable=False),
    sa.Column('packages', JSONB, nullable=False),
    sa.Column('failure', sa.String(length=500), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("status in ('requested', 'queued', 'succeeded', 'failed', 'declined')", name=op.f('ck_qa_dependency_fetches_status_valid')),
    sa.ForeignKeyConstraint(['decided_by_user_id'], ['users.id'], name=op.f('fk_qa_dependency_fetches_decided_by_user_id_users')),
    sa.ForeignKeyConstraint(['execution_job_id'], ['execution_jobs.id'], name=op.f('fk_qa_dependency_fetches_execution_job_id_execution_jobs')),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], name=op.f('fk_qa_dependency_fetches_organization_id_organizations')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_qa_dependency_fetches_project_id_projects')),
    sa.ForeignKeyConstraint(['requested_by_user_id'], ['users.id'], name=op.f('fk_qa_dependency_fetches_requested_by_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_qa_dependency_fetches')),
    sa.UniqueConstraint('project_id', 'number', name='uq_qa_fetch_number')
    )
    op.create_index(op.f('ix_qa_dependency_fetches_project_id'), 'qa_dependency_fetches', ['project_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_qa_dependency_fetches_project_id'), table_name='qa_dependency_fetches')
    op.drop_table('qa_dependency_fetches')
    op.drop_constraint(op.f('ck_qa_evidence_belongs'), 'qa_evidence', type_='check')
    op.execute("delete from qa_evidence where result_id is null")
    op.alter_column('qa_evidence', 'uploaded_by_user_id', existing_type=sa.Uuid(), nullable=False)
    op.alter_column('qa_evidence', 'result_id', existing_type=sa.Uuid(), nullable=False)
    op.drop_index(op.f('ix_qa_evidence_run_id'), table_name='qa_evidence')
    op.drop_constraint(op.f('fk_qa_evidence_run_id_qa_runs'), 'qa_evidence', type_='foreignkey')
    op.drop_column('qa_evidence', 'run_id')
    op.drop_constraint(op.f('fk_qa_runs_execution_job_id_execution_jobs'), 'qa_runs', type_='foreignkey')
    op.drop_column('qa_runs', 'report')
    op.drop_column('qa_runs', 'execution_job_id')
    op.drop_index(op.f('ix_execution_artifacts_job_id'), table_name='execution_artifacts')
    op.drop_table('execution_artifacts')
