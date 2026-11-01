"""002_ai_video_generations

Revision ID: d4e5f6a1b2c3
Revises: ceb13bba26b8
Create Date: 2026-11-01 13:05:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd4e5f6a1b2c3'
down_revision: Union[str, Sequence[str], None] = 'ceb13bba26b8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: creates ai_video_generations table with indexes, constraints, and monetary fields."""
    op.create_table(
        'ai_video_generations',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('project_id', sa.String(length=36), nullable=True),
        sa.Column('provider', sa.String(length=50), nullable=False),
        sa.Column('model', sa.String(length=100), nullable=False),
        sa.Column('generation_mode', sa.String(length=50), nullable=False),
        sa.Column('provider_job_id', sa.String(length=255), nullable=True),
        sa.Column('provider_metadata', sa.JSON(), nullable=False),
        sa.Column('prompt', sa.String(length=2000), nullable=False),
        sa.Column('negative_prompt', sa.String(length=1000), nullable=True),
        sa.Column('source_image_asset_id', sa.String(length=36), nullable=True),
        sa.Column('input_asset_references', sa.JSON(), nullable=False),
        sa.Column('parameters', sa.JSON(), nullable=False),
        sa.Column('aspect_ratio', sa.String(length=20), nullable=False),
        sa.Column('requested_duration', sa.Float(), nullable=False),
        sa.Column('requested_resolution', sa.String(length=20), nullable=False),
        sa.Column('status', sa.String(length=50), nullable=False),
        sa.Column('progress_percentage', sa.Integer(), nullable=False),
        sa.Column('output_asset_id', sa.String(length=36), nullable=True),
        sa.Column('storage_key', sa.String(length=1024), nullable=True),
        sa.Column('output_duration', sa.Float(), nullable=True),
        sa.Column('output_resolution', sa.String(length=50), nullable=True),
        sa.Column('output_file_size', sa.BigInteger(), nullable=True),
        sa.Column('mime_type', sa.String(length=100), nullable=True),
        sa.Column('output_metadata', sa.JSON(), nullable=False),
        sa.Column('estimated_provider_cost', sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column('actual_provider_cost', sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column('original_billing_currency', sa.String(length=10), nullable=False),
        sa.Column('exchange_rate', sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column('conversion_timestamp', sa.DateTime(timezone=True), nullable=True),
        sa.Column('converted_amount', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('converted_currency', sa.String(length=10), nullable=False),
        sa.Column('idempotency_key', sa.String(length=128), nullable=False),
        sa.Column('attempt_count', sa.Integer(), nullable=False),
        sa.Column('last_error_code', sa.String(length=100), nullable=True),
        sa.Column('last_error_message', sa.String(length=1000), nullable=True),
        sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['output_asset_id'], ['assets.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['source_image_asset_id'], ['assets.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id')
    )

    with op.batch_alter_table('ai_video_generations', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_ai_video_generations_idempotency_key'), ['idempotency_key'], unique=True)
        batch_op.create_index(batch_op.f('ix_ai_video_generations_user_id'), ['user_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_ai_video_generations_project_id'), ['project_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_ai_video_generations_status'), ['status'], unique=False)
        batch_op.create_index(batch_op.f('ix_ai_video_generations_provider'), ['provider'], unique=False)
        batch_op.create_index(batch_op.f('ix_ai_video_generations_generation_mode'), ['generation_mode'], unique=False)
        batch_op.create_index(batch_op.f('ix_ai_video_generations_provider_job_id'), ['provider_job_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_ai_video_generations_output_asset_id'), ['output_asset_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_ai_video_generations_source_image_asset_id'), ['source_image_asset_id'], unique=False)
        batch_op.create_index('ix_ai_video_user_status', ['user_id', 'status'], unique=False)
        batch_op.create_index('ix_ai_video_created_at', ['created_at'], unique=False)


def downgrade() -> None:
    """Downgrade schema: cleanly drops ai_video_generations table and indexes."""
    with op.batch_alter_table('ai_video_generations', schema=None) as batch_op:
        batch_op.drop_index('ix_ai_video_created_at')
        batch_op.drop_index('ix_ai_video_user_status')
        batch_op.drop_index(batch_op.f('ix_ai_video_generations_source_image_asset_id'))
        batch_op.drop_index(batch_op.f('ix_ai_video_generations_output_asset_id'))
        batch_op.drop_index(batch_op.f('ix_ai_video_generations_provider_job_id'))
        batch_op.drop_index(batch_op.f('ix_ai_video_generations_generation_mode'))
        batch_op.drop_index(batch_op.f('ix_ai_video_generations_provider'))
        batch_op.drop_index(batch_op.f('ix_ai_video_generations_status'))
        batch_op.drop_index(batch_op.f('ix_ai_video_generations_project_id'))
        batch_op.drop_index(batch_op.f('ix_ai_video_generations_user_id'))
        batch_op.drop_index(batch_op.f('ix_ai_video_generations_idempotency_key'))

    op.drop_table('ai_video_generations')

