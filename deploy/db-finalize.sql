-- Run as insta_migrator after the schema migration/seed.
--
-- The API role gets DML on business tables, but no DELETE/DDL on the login
-- lock tables. The audit trigger runs as its owner (SECURITY DEFINER) so the
-- API can write an audit event without having direct access to the audit table.

GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO insta_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO insta_app;

REVOKE DELETE, TRUNCATE, REFERENCES, TRIGGER
    ON public.login_attempts, public.ip_attempts FROM insta_app;
REVOKE ALL ON public.security_audit FROM insta_app;
REVOKE ALL ON SEQUENCE public.security_audit_id_seq FROM insta_app;

DROP TRIGGER IF EXISTS trg_login_attempts_audit ON public.login_attempts;
CREATE TRIGGER trg_login_attempts_audit
    AFTER INSERT OR UPDATE OR DELETE ON public.login_attempts
    FOR EACH ROW EXECUTE FUNCTION public.audit_lock_change();

DROP TRIGGER IF EXISTS trg_ip_attempts_audit ON public.ip_attempts;
CREATE TRIGGER trg_ip_attempts_audit
    AFTER INSERT OR UPDATE OR DELETE ON public.ip_attempts
    FOR EACH ROW EXECUTE FUNCTION public.audit_lock_change();
