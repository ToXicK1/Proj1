"""QA & Security, part 3d: quality reports, sign-off, and UAT (runs of kind uat, temporary UAT previews).

Revision ID: 0043_qa_signoff_uat
Revises: 0042_qa_security
Create Date: 2026-12-02 10:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0043_qa_signoff_uat'
down_revision = '0042_qa_security'
branch_labels = None
depends_on = None

JSONB = postgresql.JSONB(astext_type=sa.Text())
NOW = sa.text('now()')


def upgrade() -> None:
    op.drop_constraint(op.f('ck_qa_runs_kind_valid'), 'qa_runs', type_='check')
    op.create_check_constraint(op.f('ck_qa_runs_kind_valid'), 'qa_runs', "kind in ('manual', 'automated', 'uat')")
    op.create_table('qa_quality_reports',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('number', sa.Integer(), nullable=False),
    sa.Column('commit_sha', sa.String(length=40), nullable=False),
    sa.Column('commit_source', sa.String(length=80), nullable=False),
    sa.Column('data', JSONB, nullable=False),
    sa.Column('gates', JSONB, nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('created_by_user_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
    sa.ForeignKeyConstraint(['created_by_user_id'], ['users.id'], name=op.f('fk_qa_quality_reports_created_by_user_id_users')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_qa_quality_reports_project_id_projects')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_qa_quality_reports')),
    sa.UniqueConstraint('project_id', 'number', name='uq_qa_quality_report_number')
    )
    op.create_index(op.f('ix_qa_quality_reports_project_id'), 'qa_quality_reports', ['project_id'], unique=False)
    op.create_table('qa_signoffs',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('organization_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('number', sa.Integer(), nullable=False),
    sa.Column('report_id', sa.Uuid(), nullable=False),
    sa.Column('commit_sha', sa.String(length=40), nullable=False),
    sa.Column('status', sa.String(length=24), nullable=False),
    sa.Column('ai_recommendation', JSONB, nullable=False),
    sa.Column('decision_note', sa.String(length=2000), nullable=False),
    sa.Column('requested_by_user_id', sa.Uuid(), nullable=False),
    sa.Column('decided_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
    sa.CheckConstraint("status in ('reviewing', 'awaiting_decision', 'approved', 'rejected')", name=op.f('ck_qa_signoffs_status_valid')),
    sa.ForeignKeyConstraint(['decided_by_user_id'], ['users.id'], name=op.f('fk_qa_signoffs_decided_by_user_id_users')),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], name=op.f('fk_qa_signoffs_organization_id_organizations')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_qa_signoffs_project_id_projects')),
    sa.ForeignKeyConstraint(['report_id'], ['qa_quality_reports.id'], name=op.f('fk_qa_signoffs_report_id_qa_quality_reports')),
    sa.ForeignKeyConstraint(['requested_by_user_id'], ['users.id'], name=op.f('fk_qa_signoffs_requested_by_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_qa_signoffs')),
    sa.UniqueConstraint('project_id', 'number', name='uq_qa_signoff_number')
    )
    op.create_index(op.f('ix_qa_signoffs_project_id'), 'qa_signoffs', ['project_id'], unique=False)
    op.create_table('qa_uat_previews',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('run_id', sa.Uuid(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('commit_sha', sa.String(length=40), nullable=False),
    sa.Column('target', sa.String(length=200), nullable=False),
    sa.Column('execution_job_id', sa.Uuid(), nullable=True),
    sa.Column('failure', sa.String(length=500), nullable=False),
    sa.Column('started_by_user_id', sa.Uuid(), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
    sa.Column('stopped_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("status in ('starting', 'ready', 'stopped', 'failed')", name=op.f('ck_qa_uat_previews_status_valid')),
    sa.ForeignKeyConstraint(['execution_job_id'], ['execution_jobs.id'], name=op.f('fk_qa_uat_previews_execution_job_id_execution_jobs')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_qa_uat_previews_project_id_projects')),
    sa.ForeignKeyConstraint(['run_id'], ['qa_runs.id'], name=op.f('fk_qa_uat_previews_run_id_qa_runs')),
    sa.ForeignKeyConstraint(['started_by_user_id'], ['users.id'], name=op.f('fk_qa_uat_previews_started_by_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_qa_uat_previews'))
    )
    op.create_index(op.f('ix_qa_uat_previews_project_id'), 'qa_uat_previews', ['project_id'], unique=False)
    op.create_index(op.f('ix_qa_uat_previews_run_id'), 'qa_uat_previews', ['run_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_qa_uat_previews_run_id'), table_name='qa_uat_previews')
    op.drop_index(op.f('ix_qa_uat_previews_project_id'), table_name='qa_uat_previews')
    op.drop_table('qa_uat_previews')
    op.drop_index(op.f('ix_qa_signoffs_project_id'), table_name='qa_signoffs')
    op.drop_table('qa_signoffs')
    op.drop_index(op.f('ix_qa_quality_reports_project_id'), table_name='qa_quality_reports')
    op.drop_table('qa_quality_reports')
    op.execute("delete from qa_results where run_id in (select id from qa_runs where kind = 'uat')")
    op.execute("delete from qa_runs where kind = 'uat'")
    op.drop_constraint(op.f('ck_qa_runs_kind_valid'), 'qa_runs', type_='check')
    op.create_check_constraint(op.f('ck_qa_runs_kind_valid'), 'qa_runs', "kind in ('manual', 'automated')")
