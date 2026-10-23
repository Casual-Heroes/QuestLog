"""Idempotently install the Play Together request schema."""

from sqlalchemy import text

from app.db import get_db_session


USER_COLUMNS = {
    "allow_play_together_requests": "BOOLEAN NOT NULL DEFAULT FALSE",
    "notify_play_together_questlog": "BOOLEAN NOT NULL DEFAULT TRUE",
    "notify_play_together_discord": "BOOLEAN NOT NULL DEFAULT FALSE",
    "notify_play_together_fluxer": "BOOLEAN NOT NULL DEFAULT FALSE",
}


def run():
    with get_db_session() as db:
        for name, definition in USER_COLUMNS.items():
            exists = db.execute(text(
                "SELECT 1 FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='web_users' "
                "AND COLUMN_NAME=:name LIMIT 1"
            ), {"name": name}).fetchone()
            if not exists:
                db.execute(text(f"ALTER TABLE web_users ADD COLUMN {name} {definition}"))

        db.execute(text("""
            CREATE TABLE IF NOT EXISTS web_play_together_requests (
                id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
                public_token VARCHAR(48) NOT NULL UNIQUE,
                requester_id INT NOT NULL,
                recipient_id INT NOT NULL,
                game_name VARCHAR(200) NOT NULL,
                steam_appid INT NULL,
                session_started_at BIGINT NOT NULL,
                note VARCHAR(500) NULL,
                status VARCHAR(20) NOT NULL DEFAULT 'pending',
                lfg_group_id INT NULL,
                created_at BIGINT NOT NULL,
                expires_at BIGINT NOT NULL,
                responded_at BIGINT NULL,
                INDEX idx_play_request_recipient_status (recipient_id, status, created_at),
                INDEX idx_play_request_requester_status (requester_id, status, created_at),
                INDEX idx_play_request_session (recipient_id, session_started_at),
                CONSTRAINT fk_play_request_requester FOREIGN KEY (requester_id)
                    REFERENCES web_users(id) ON DELETE CASCADE,
                CONSTRAINT fk_play_request_recipient FOREIGN KEY (recipient_id)
                    REFERENCES web_users(id) ON DELETE CASCADE,
                CONSTRAINT fk_play_request_lfg FOREIGN KEY (lfg_group_id)
                    REFERENCES web_lfg_groups(id) ON DELETE SET NULL
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """))
        db.commit()


if __name__ == "__main__":
    run()
