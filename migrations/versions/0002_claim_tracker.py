"""Claim tracker: checked claims, the queue of new ones, and the texts they were seen in."""

from alembic import op

revision = "claim_tracker_01"
down_revision = "0001"


def upgrade() -> None:
    op.execute("""
    CREATE TABLE claim_tracker_claims (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        text text NOT NULL,
        key text NOT NULL, -- the words of the text, so that spelling differences do not add it twice
        verdict text NOT NULL CHECK (verdict IN ('true', 'mostly true', 'misleading', 'false', 'unproven')),
        explanation text NOT NULL,
        source_url text NOT NULL,
        checked_on date NOT NULL,
        version int NOT NULL DEFAULT 1,
        updated_by text NOT NULL,
        embedding vector(384),
        UNIQUE (org_id, key)
    );
    CREATE INDEX ON claim_tracker_claims (org_id, id DESC);
    CREATE INDEX ON claim_tracker_claims (org_id, id) WHERE embedding IS NULL;

    CREATE TABLE claim_tracker_documents (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        title text NOT NULL,
        text text NOT NULL,
        use_ai boolean NOT NULL,
        status text NOT NULL DEFAULT 'working' CHECK (status IN ('working', 'ready', 'failed')),
        run int NOT NULL DEFAULT 1,
        digest text,
        recorded boolean NOT NULL DEFAULT false,
        error text,
        result jsonb NOT NULL DEFAULT '{}',
        created_by text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX ON claim_tracker_documents (org_id, id DESC);
    CREATE INDEX ON claim_tracker_documents (org_id, digest) WHERE recorded;

    CREATE TABLE claim_tracker_queue (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        text text NOT NULL,
        reasons text NOT NULL,
        similar_claims uuid[] NOT NULL,
        status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'checked', 'dismissed')),
        handled_by text,
        handled_at timestamptz,
        created_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX ON claim_tracker_queue (org_id, id) WHERE status = 'open';

    CREATE TABLE claim_tracker_sightings (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        document_id uuid NOT NULL REFERENCES claim_tracker_documents ON DELETE CASCADE,
        quote text NOT NULL,
        claim_id uuid REFERENCES claim_tracker_claims ON DELETE CASCADE,
        queue_id uuid REFERENCES claim_tracker_queue ON DELETE CASCADE,
        CHECK (num_nonnulls(claim_id, queue_id) = 1)
    );
    CREATE INDEX ON claim_tracker_sightings (document_id);
    CREATE INDEX ON claim_tracker_sightings (claim_id, document_id DESC);
    CREATE INDEX ON claim_tracker_sightings (queue_id, document_id);
    """)
    for table in ("claims", "documents", "queue", "sightings"):
        op.execute(f"""
        ALTER TABLE claim_tracker_{table} ENABLE ROW LEVEL SECURITY;
        CREATE POLICY own_organization ON claim_tracker_{table} TO app
            USING (org_id = nullif(current_setting('app.org_id', true), '')::uuid)
            WITH CHECK (org_id = nullif(current_setting('app.org_id', true), '')::uuid);
        """)


def downgrade() -> None:
    op.execute(
        "DROP TABLE claim_tracker_sightings, claim_tracker_queue, claim_tracker_documents, claim_tracker_claims"
    )
