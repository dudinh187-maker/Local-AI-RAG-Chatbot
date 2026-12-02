-- ============================================================================
-- MIGRATION BO SUNG CHO GIAO DIEN WEB & TRANG QUAN TRI /admin
-- Chay an toan tren DB da khoi tao tu 02_Data/schema.sql (khong mat du lieu)
-- Luu y: FastAPI cung tu dong kiem tra va chay cac lenh nay khi khoi dong.
-- ============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS newsletter_subscribers (
    subscriber_id SERIAL PRIMARY KEY,
    email VARCHAR(150) NOT NULL UNIQUE,
    subscribed_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);

ALTER TABLE contact_leads ADD COLUMN IF NOT EXISTS ticket_code VARCHAR(32);
ALTER TABLE contact_leads ADD COLUMN IF NOT EXISTS note TEXT;
ALTER TABLE contact_leads ADD COLUMN IF NOT EXISTS admin_note TEXT DEFAULT '';
ALTER TABLE contact_leads ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ;
ALTER TABLE contact_leads ALTER COLUMN email DROP NOT NULL;

UPDATE contact_leads
SET ticket_code = '168W-' || LPAD(lead_id::text, 4, '0')
WHERE ticket_code IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_conversation_sessions_token
    ON conversation_sessions(session_token);

CREATE UNIQUE INDEX IF NOT EXISTS uq_contact_leads_ticket_code
    ON contact_leads(ticket_code);

COMMIT;
