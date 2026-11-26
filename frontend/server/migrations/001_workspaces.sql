BEGIN;

CREATE SCHEMA IF NOT EXISTS argus_hosted;
REVOKE ALL ON SCHEMA argus_hosted FROM PUBLIC;

DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'argus_runtime') THEN
    CREATE ROLE argus_runtime NOLOGIN;
  END IF;
END;
$$;

CREATE TABLE IF NOT EXISTS argus_hosted.workspaces (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_user_id text NOT NULL UNIQUE,
  created_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE argus_hosted.workspaces ENABLE ROW LEVEL SECURITY;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT FROM pg_policies
    WHERE schemaname = 'argus_hosted' AND tablename = 'workspaces' AND policyname = 'workspace_owner'
  ) THEN
    CREATE POLICY workspace_owner ON argus_hosted.workspaces
      TO argus_runtime
      USING (owner_user_id = current_setting('argus.user_id', true))
      WITH CHECK (owner_user_id = current_setting('argus.user_id', true));
  END IF;
END;
$$;

GRANT USAGE ON SCHEMA argus_hosted TO argus_runtime;
GRANT SELECT ON argus_hosted.workspaces TO argus_runtime;
GRANT INSERT (owner_user_id) ON argus_hosted.workspaces TO argus_runtime;

COMMIT;
