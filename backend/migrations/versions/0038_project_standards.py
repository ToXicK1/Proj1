"""Project standards: documents an administrator gives at project creation, read, turned into rules and approved.

Adds project_standards, projects.standards_required (false for every existing project), and the project_profile rule
scope (one project's rules for one role).

Revision ID: 0038_project_standards
Revises: 0037_codebase_explorer
Create Date: 2026-11-30 11:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0038_project_standards'
down_revision = '0037_codebase_explorer'
branch_labels = None
depends_on = None

OLD_SCOPES = "scope_type in ('organization', 'team', 'project', 'profile', 'stage', 'agent')"
NEW_SCOPES = "scope_type in ('organization', 'team', 'project', 'profile', 'project_profile', 'stage', 'agent')"


def upgrade() -> None:
    op.add_column('projects', sa.Column('standards_required', sa.Boolean(), server_default='false', nullable=False))
    op.drop_constraint(op.f('ck_rules_scope_valid'), 'rules', type_='check')
    op.create_check_constraint(op.f('ck_rules_scope_valid'), 'rules', NEW_SCOPES)
    op.create_table('project_standards',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('organization_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('area', sa.String(length=32), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('file_object_id', sa.Uuid(), nullable=False),
    sa.Column('filename', sa.String(length=200), nullable=False),
    sa.Column('content_type', sa.String(length=100), nullable=False),
    sa.Column('size_bytes', sa.Integer(), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('text_truncated', sa.Boolean(), nullable=False),
    sa.Column('pages', sa.Integer(), nullable=True),
    sa.Column('drafted_rules', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('rules', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('failure', sa.String(length=300), nullable=False),
    sa.Column('uploaded_by_user_id', sa.Uuid(), nullable=False),
    sa.Column('approved_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("area in ('general', 'project_manager', 'business_analyst', 'solution_architect', 'ui_ux_designer', 'software_developer', 'qa_security', 'devops_release')", name=op.f('ck_project_standards_area_valid')),
    sa.CheckConstraint("status in ('reading', 'drafting', 'review', 'approved', 'superseded', 'failed')", name=op.f('ck_project_standards_status_valid')),
    sa.ForeignKeyConstraint(['approved_by_user_id'], ['users.id'], name=op.f('fk_project_standards_approved_by_user_id_users')),
    sa.ForeignKeyConstraint(['file_object_id'], ['stored_objects.id'], name=op.f('fk_project_standards_file_object_id_stored_objects')),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], name=op.f('fk_project_standards_organization_id_organizations')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_project_standards_project_id_projects')),
    sa.ForeignKeyConstraint(['uploaded_by_user_id'], ['users.id'], name=op.f('fk_project_standards_uploaded_by_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_project_standards')),
    sa.UniqueConstraint('project_id', 'area', 'version', name='uq_project_standards_area_version')
    )
    op.create_index(op.f('ix_project_standards_project_id'), 'project_standards', ['project_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_project_standards_project_id'), table_name='project_standards')
    op.drop_table('project_standards')
    op.execute("update rules set status = 'retired' where scope_type = 'project_profile'")
    op.execute("delete from rule_versions where rule_id in (select id from rules where scope_type = 'project_profile')")
    op.execute("delete from rules where scope_type = 'project_profile'")
    op.drop_constraint(op.f('ck_rules_scope_valid'), 'rules', type_='check')
    op.create_check_constraint(op.f('ck_rules_scope_valid'), 'rules', OLD_SCOPES)
    op.drop_column('projects', 'standards_required')
