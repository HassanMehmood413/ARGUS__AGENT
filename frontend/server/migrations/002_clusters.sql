BEGIN;

CREATE TABLE IF NOT EXISTS argus_hosted.clusters (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_user_id text NOT NULL REFERENCES argus_hosted.workspaces(owner_user_id) ON DELETE CASCADE,
  name text NOT NULL CHECK (length(name) BETWEEN 1 AND 60),
  namespaces text[] NOT NULL CHECK (cardinality(namespaces) BETWEEN 1 AND 20),
  token_hash text NOT NULL UNIQUE CHECK (length(token_hash) = 64),
  snapshot jsonb,
  last_seen_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS clusters_by_owner ON argus_hosted.clusters(owner_user_id, created_at);
ALTER TABLE argus_hosted.clusters ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS clusters_read ON argus_hosted.clusters;
CREATE POLICY clusters_read ON argus_hosted.clusters FOR SELECT TO argus_runtime
  USING (owner_user_id = current_setting('argus.user_id', true)
      OR token_hash = current_setting('argus.cluster_token_hash', true));
DROP POLICY IF EXISTS clusters_create ON argus_hosted.clusters;
CREATE POLICY clusters_create ON argus_hosted.clusters FOR INSERT TO argus_runtime
  WITH CHECK (owner_user_id = current_setting('argus.user_id', true));
DROP POLICY IF EXISTS clusters_disconnect ON argus_hosted.clusters;
CREATE POLICY clusters_disconnect ON argus_hosted.clusters FOR DELETE TO argus_runtime
  USING (owner_user_id = current_setting('argus.user_id', true));
DROP POLICY IF EXISTS clusters_sync ON argus_hosted.clusters;
CREATE POLICY clusters_sync ON argus_hosted.clusters FOR UPDATE TO argus_runtime
  USING (token_hash = current_setting('argus.cluster_token_hash', true))
  WITH CHECK (token_hash = current_setting('argus.cluster_token_hash', true));

GRANT SELECT, DELETE ON argus_hosted.clusters TO argus_runtime;
GRANT INSERT (owner_user_id, name, namespaces, token_hash),
      UPDATE (snapshot, last_seen_at) ON argus_hosted.clusters TO argus_runtime;

COMMIT;
