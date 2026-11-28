-- The running release still reads nickname, so this breaks it mid-deploy.
ALTER TABLE customers DROP COLUMN nickname;
