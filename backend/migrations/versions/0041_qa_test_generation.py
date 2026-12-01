"""The QA Test Case Generation agent's runs (qa_generations): parameters, requirement analysis, report, provenance.

Revision ID: 0041_qa_test_generation
Revises: 0040_qa_automated_runs
Create Date: 2026-12-01 12:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0041_qa_test_generation'
down_revision = '0040_qa_automated_runs'
branch_labels = None
depends_on = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.create_table('qa_generations',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('organization_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('number', sa.Integer(), nullable=False),
    sa.Column('trigger', sa.String(length=16), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('requested_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('params', JSONB, nullable=False),
    sa.Column('analysis', JSONB, nullable=False),
    sa.Column('report', JSONB, nullable=False),
    sa.Column('agent_key', sa.String(length=100), nullable=False),
    sa.Column('agent_version_id', sa.Uuid(), nullable=True),
    sa.Column('agent_run_ids', JSONB, nullable=False),
    sa.Column('failure', sa.String(length=500), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("trigger in ('ba_approval', 'on_demand', 'revision', 'impact')", name=op.f('ck_qa_generations_trigger_valid')),
    sa.CheckConstraint("status in ('pending', 'analysing', 'generating', 'completed', 'failed')", name=op.f('ck_qa_generations_status_valid')),
    sa.ForeignKeyConstraint(['agent_version_id'], ['agent_config_versions.id'], name=op.f('fk_qa_generations_agent_version_id_agent_config_versions')),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], name=op.f('fk_qa_generations_organization_id_organizations')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_qa_generations_project_id_projects')),
    sa.ForeignKeyConstraint(['requested_by_user_id'], ['users.id'], name=op.f('fk_qa_generations_requested_by_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_qa_generations')),
    sa.UniqueConstraint('project_id', 'number', name='uq_qa_generation_number')
    )
    op.create_index(op.f('ix_qa_generations_project_id'), 'qa_generations', ['project_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_qa_generations_project_id'), table_name='qa_generations')
    op.drop_table('qa_generations')
