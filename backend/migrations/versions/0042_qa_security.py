"""QA & Security, part 3c: security scans, findings tracked across scans, vulnerability database downloads.

Revision ID: 0042_qa_security
Revises: 0041_qa_test_generation
Create Date: 2026-12-01 18:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0042_qa_security'
down_revision = '0041_qa_test_generation'
branch_labels = None
depends_on = None

JSONB = postgresql.JSONB(astext_type=sa.Text())
NOW = sa.text('now()')


def upgrade() -> None:
    op.create_table('qa_security_scans',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('organization_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('number', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('commit_sha', sa.String(length=40), nullable=False),
    sa.Column('commit_source', sa.String(length=80), nullable=False),
    sa.Column('kinds', JSONB, nullable=False),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.Column('active_reason', sa.String(length=1000), nullable=False),
    sa.Column('authorised_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('database', JSONB, nullable=False),
    sa.Column('execution_job_id', sa.Uuid(), nullable=True),
    sa.Column('summary', JSONB, nullable=False),
    sa.Column('report', JSONB, nullable=False),
    sa.Column('failure', sa.String(length=500), nullable=False),
    sa.Column('started_by_user_id', sa.Uuid(), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("status in ('running', 'completed', 'failed')", name=op.f('ck_qa_security_scans_status_valid')),
    sa.ForeignKeyConstraint(['authorised_by_user_id'], ['users.id'], name=op.f('fk_qa_security_scans_authorised_by_user_id_users')),
    sa.ForeignKeyConstraint(['execution_job_id'], ['execution_jobs.id'], name=op.f('fk_qa_security_scans_execution_job_id_execution_jobs')),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], name=op.f('fk_qa_security_scans_organization_id_organizations')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_qa_security_scans_project_id_projects')),
    sa.ForeignKeyConstraint(['started_by_user_id'], ['users.id'], name=op.f('fk_qa_security_scans_started_by_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_qa_security_scans')),
    sa.UniqueConstraint('project_id', 'number', name='uq_qa_security_scan_number')
    )
    op.create_index(op.f('ix_qa_security_scans_project_id'), 'qa_security_scans', ['project_id'], unique=False)
    op.create_table('qa_findings',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('number', sa.Integer(), nullable=False),
    sa.Column('fingerprint', sa.String(length=64), nullable=False),
    sa.Column('tool', sa.String(length=16), nullable=False),
    sa.Column('category', sa.String(length=16), nullable=False),
    sa.Column('rule_id', sa.String(length=120), nullable=False),
    sa.Column('title', sa.String(length=300), nullable=False),
    sa.Column('severity', sa.String(length=16), nullable=False),
    sa.Column('location', sa.String(length=500), nullable=False),
    sa.Column('fixed_version', sa.String(length=120), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('references', JSONB, nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('triage_note', sa.String(length=2000), nullable=False),
    sa.Column('triaged_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('defect_item_id', sa.Uuid(), nullable=True),
    sa.Column('first_scan_id', sa.Uuid(), nullable=True),
    sa.Column('last_scan_id', sa.Uuid(), nullable=True),
    sa.Column('seen_in_latest', sa.Boolean(), nullable=False),
    sa.Column('created_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
    sa.CheckConstraint("tool in ('trivy', 'zap', 'manual')", name=op.f('ck_qa_findings_tool_valid')),
    sa.CheckConstraint("category in ('vulnerability', 'secret', 'web', 'other')", name=op.f('ck_qa_findings_category_valid')),
    sa.CheckConstraint("severity in ('critical', 'high', 'medium', 'low', 'info', 'unknown')", name=op.f('ck_qa_findings_severity_valid')),
    sa.CheckConstraint("status in ('open', 'confirmed', 'false_positive', 'accepted_risk', 'fixed')", name=op.f('ck_qa_findings_status_valid')),
    sa.ForeignKeyConstraint(['created_by_user_id'], ['users.id'], name=op.f('fk_qa_findings_created_by_user_id_users')),
    sa.ForeignKeyConstraint(['defect_item_id'], ['work_items.id'], name=op.f('fk_qa_findings_defect_item_id_work_items')),
    sa.ForeignKeyConstraint(['first_scan_id'], ['qa_security_scans.id'], name=op.f('fk_qa_findings_first_scan_id_qa_security_scans')),
    sa.ForeignKeyConstraint(['last_scan_id'], ['qa_security_scans.id'], name=op.f('fk_qa_findings_last_scan_id_qa_security_scans')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_qa_findings_project_id_projects')),
    sa.ForeignKeyConstraint(['triaged_by_user_id'], ['users.id'], name=op.f('fk_qa_findings_triaged_by_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_qa_findings')),
    sa.UniqueConstraint('project_id', 'fingerprint', name='uq_qa_finding_fingerprint')
    )
    op.create_index(op.f('ix_qa_findings_project_id'), 'qa_findings', ['project_id'], unique=False)
    op.create_table('qa_vulndb_updates',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('organization_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('requested_by_user_id', sa.Uuid(), nullable=False),
    sa.Column('execution_job_id', sa.Uuid(), nullable=True),
    sa.Column('metadata', JSONB, nullable=False),
    sa.Column('failure', sa.String(length=500), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("status in ('queued', 'succeeded', 'failed')", name=op.f('ck_qa_vulndb_updates_status_valid')),
    sa.ForeignKeyConstraint(['execution_job_id'], ['execution_jobs.id'], name=op.f('fk_qa_vulndb_updates_execution_job_id_execution_jobs')),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], name=op.f('fk_qa_vulndb_updates_organization_id_organizations')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_qa_vulndb_updates_project_id_projects')),
    sa.ForeignKeyConstraint(['requested_by_user_id'], ['users.id'], name=op.f('fk_qa_vulndb_updates_requested_by_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_qa_vulndb_updates'))
    )
    op.create_index(op.f('ix_qa_vulndb_updates_organization_id'), 'qa_vulndb_updates', ['organization_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_qa_vulndb_updates_organization_id'), table_name='qa_vulndb_updates')
    op.drop_table('qa_vulndb_updates')
    op.drop_index(op.f('ix_qa_findings_project_id'), table_name='qa_findings')
    op.drop_table('qa_findings')
    op.drop_index(op.f('ix_qa_security_scans_project_id'), table_name='qa_security_scans')
    op.drop_table('qa_security_scans')
